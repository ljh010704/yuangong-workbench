"""Small standard-library XLSX/CSV importer. Preserves source report profit; never invents order precision."""
import base64
import csv
from datetime import datetime,timedelta
from decimal import Decimal,InvalidOperation
import hashlib
import io
import json
import re
import uuid
import xml.etree.ElementTree as ET
import zipfile

HEADERS=['店铺名称','下单时间','订单编号','销售金额','达人佣金','平台扣点','采购金额','采购单数','采购订单号','增值服务费','中转仓','利润','利润率(%)']
MONEY=['销售金额','达人佣金','平台扣点','采购金额','增值服务费','中转仓','利润']
NS={'s':'http://schemas.openxmlformats.org/spreadsheetml/2006/main'}

class OrderImport:
    def __init__(self,ops):
        self.ops=ops
        with ops.db() as db:db.executescript('''
        CREATE TABLE IF NOT EXISTS import_batches(id TEXT PRIMARY KEY,actor_id INTEGER NOT NULL,filename TEXT NOT NULL,digest TEXT NOT NULL,rows TEXT NOT NULL,status TEXT NOT NULL,created REAL NOT NULL);
        CREATE TABLE IF NOT EXISTS imported_orders(id TEXT PRIMARY KEY,shop_id TEXT NOT NULL,order_ref TEXT NOT NULL,value TEXT NOT NULL,batch_id TEXT NOT NULL,active INTEGER NOT NULL DEFAULT 1,UNIQUE(shop_id,order_ref));
        CREATE TABLE IF NOT EXISTS import_changes(id INTEGER PRIMARY KEY,batch_id TEXT NOT NULL,order_id TEXT NOT NULL,before_value TEXT,previous_batch TEXT,before_active INTEGER,after_value TEXT NOT NULL);
        INSERT OR IGNORE INTO schema_version VALUES(5);
        ''')
    def xml(self,z,name):
        value=z.read(name)
        self.ops.require(len(value)<=8_000_000 and b'<!DOCTYPE' not in value.upper(),'Excel XML过大或包含不支持的声明')
        return ET.fromstring(value)
    def xlsx(self,raw):
        with zipfile.ZipFile(io.BytesIO(raw)) as z:
            self.ops.require(len(z.infolist())<=1000 and sum(i.file_size for i in z.infolist())<=25_000_000,'Excel解压大小超出限制')
            strings=[]
            if 'xl/sharedStrings.xml' in z.namelist():
                strings=[''.join(t.text or '' for t in si.findall('.//s:t',NS)) for si in self.xml(z,'xl/sharedStrings.xml').findall('s:si',NS)]
            workbook=self.xml(z,'xl/workbook.xml');sheet=workbook.find('s:sheets/s:sheet',NS);self.ops.require(sheet is not None,'Excel没有工作表')
            relation=sheet.get('{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id')
            rels=self.xml(z,'xl/_rels/workbook.xml.rels');target=next((r.get('Target') for r in rels if r.get('Id')==relation),None)
            self.ops.require(isinstance(target,str) and '..' not in target,'工作表路径无效');path=target.lstrip('/') if target.startswith('/') else 'xl/'+target
            percent_styles=set()
            if 'xl/styles.xml' in z.namelist():
                styles=self.xml(z,'xl/styles.xml');formats={int(n.get('numFmtId')):n.get('formatCode','') for n in styles.findall('s:numFmts/s:numFmt',NS)}
                for i,xf in enumerate(styles.findall('s:cellXfs/s:xf',NS)):
                    number=int(xf.get('numFmtId','0'))
                    if number in (9,10) or '%' in formats.get(number,''):percent_styles.add(i)
            rows=[]
            for row in self.xml(z,path).findall('s:sheetData/s:row',NS):
                cells={}
                for cell in row.findall('s:c',NS):
                    address=cell.get('r','');match=re.fullmatch(r'([A-Z]+)([0-9]+)',address);self.ops.require(match is not None,'Excel单元格地址无效')
                    index=0
                    for ch in match[1]:index=index*26+ord(ch)-64
                    self.ops.require(index<=200,'列数过多');kind=cell.get('t','n');value=cell.find('s:v',NS);text=value.text if value is not None else ''
                    self.ops.require(cell.find('s:f',NS) is None,'暂不接受公式单元格，请导出为值后导入')
                    if kind=='s':text=strings[int(text)]
                    elif kind=='inlineStr':text=''.join(t.text or '' for t in cell.findall('.//s:t',NS))
                    cells[index-1]={'value':text or '', 'numeric':kind not in ('s','inlineStr','str') and bool(text),'percent':int(cell.get('s','0')) in percent_styles}
                if cells:rows.append([cells.get(i,{'value':'','numeric':False}) for i in range(max(cells)+1)])
            return rows
    def read(self,filename,content):
        try:raw=base64.b64decode(content,validate=True)
        except Exception:raise self.ops.Error('上传内容编码无效',400)
        self.ops.require(0<len(raw)<=8_000_000,'文件为空或超过8MB')
        try:
            if filename.lower().endswith('.xlsx'):rows=self.xlsx(raw)
            elif filename.lower().endswith('.csv'):rows=[[{'value':c,'numeric':False} for c in row] for row in csv.reader(io.StringIO(raw.decode('utf-8-sig')))]
            else:raise self.ops.Error('仅支持.xlsx或UTF-8 CSV',400)
        except (ValueError,IndexError,KeyError,ET.ParseError,zipfile.BadZipFile,RuntimeError,NotImplementedError,zipfile.LargeZipFile):raise self.ops.Error('文件结构无效，请使用原始订单报表导出',400)
        self.ops.require(rows and len(rows)<=10001,'文件为空或超过10000行')
        headers=[c['value'].strip() for c in rows[0]]
        self.ops.require(all(h in headers for h in HEADERS) and len(set(headers))==len(headers),'缺少必填列或表头重复，需按原13列订单规范导出')
        records=[]
        for line,row in enumerate(rows[1:],2):
            if not any(c['value'].strip() for c in row):continue
            records.append((line,{h:row[headers.index(h)] if headers.index(h)<len(row) else {'value':'','numeric':False} for h in HEADERS}))
        return raw,records
    def normalized(self,cells):
        raw={k:v['value'].strip() for k,v in cells.items()};order=raw['订单编号']
        self.ops.require(order and len(order)<=100,'订单编号缺失或过长')
        self.ops.require(re.fullmatch(r'[+-]?[0-9]+(?:\.[0-9]+)?[eE][+-]?[0-9]+',order) is None,'订单号为科学计数法，可能精度已丢失，请导出原始文本')
        self.ops.require(not (cells['订单编号']['numeric'] and (len(order.replace('.',''))>=16 or 'e' in order.lower())),'长订单号为数值或科学计数法，可能精度已丢失，请重新导出文本；不补造号码')
        from operations import TZ
        try:
            if cells['下单时间']['numeric']:
                dt=datetime(1899,12,30)+timedelta(days=float(raw['下单时间']));date=dt.replace(tzinfo=TZ)
            else:
                date=datetime.fromisoformat(raw['下单时间'])
                if date.tzinfo is None:date=date.replace(tzinfo=TZ)
            self.ops.require(2000<=date.year<=2100,'下单日期超出范围')
            number=Decimal(raw['采购单数']);purchase=int(number);self.ops.require(number.is_finite() and number==purchase and purchase>=0,'采购单数须为非负整数')
        except (ValueError,OverflowError,InvalidOperation):raise self.ops.Error('下单时间或采购单数无效',400)
        values={}
        for key in MONEY:
            try:
                number=Decimal(raw[key]);self.ops.require(number.is_finite() and number==number.quantize(Decimal('.01')),'金额最多两位小数且不能为NaN')
                self.ops.require(key=='利润' or number>=0,'成本/销售金额不可为负')
                values[key]=int(number*100)
            except InvalidOperation:raise self.ops.Error('无效金额：'+key,400)
        try:
            percent=Decimal(raw['利润率(%)'].rstrip('%'));self.ops.require(percent.is_finite(),'利润率无效')
            if cells['利润率(%)'].get('numeric') and cells['利润率(%)'].get('percent'):percent*=100
        except InvalidOperation:raise self.ops.Error('利润率无效',400)
        calculated=values['销售金额']-sum(values[k] for k in ['达人佣金','平台扣点','采购金额','增值服务费','中转仓'])
        return {'raw':raw,'ordered_at':date.isoformat(),'order_ref':order,'amounts_cents':values,'purchase_count':purchase,'profit_percent':str(percent),'calculated_report_profit':calculated,'profit_mismatch':calculated!=values['利润'],'note':'源报表利润，不是最终净利润；未再次扣广告、售后或拍单已含费用'}
    def preview(self,db,user,value):
        filename=self.ops.business.text(value.get('filename'),'文件名',150);raw,records=self.read(filename,value.get('content_base64',''))
        selected=value.get('shop_ids')
        if selected is None:selected=[r['id'] for r in db.execute("SELECT id FROM shops WHERE alias IN ('A','B','C')")]
        self.ops.require(isinstance(selected,list) and selected,'请选择纳入试点的店铺')
        mapping={}
        for sid in selected:
            shop=self.ops.business.shop(db,sid,user['id'],True);mapping[shop['name'].strip()]=sid
        staged=[];seen={};summary={'rows':len(records),'matched':0,'unmapped':0,'invalid':0,'duplicates':0,'conflicts':0,'warnings':0}
        for line,cells in records:
            row={'line':line,'status':'new','source_shop_name':cells['店铺名称']['value'].strip(),'shop_id':mapping.get(cells['店铺名称']['value'].strip())}
            if row['shop_id'] is None:row.update(status='unmapped',message='其他/未纳入试点，不计入汇总');summary['unmapped']+=1;staged.append(row);continue
            summary['matched']+=1
            try:
                record=self.normalized(cells);row['record']=record;key=(row['shop_id'],record['order_ref']);encoded=json.dumps(record,sort_keys=True,ensure_ascii=False)
                old=db.execute('SELECT * FROM imported_orders WHERE shop_id=? AND order_ref=? AND active=1',key).fetchone()
                if key in seen:
                    self.ops.require(seen[key]==encoded,'同一文件订单重复且内容冲突');row['status']='duplicate'
                elif old:row['status']='duplicate' if old['value']==encoded else 'conflict'
                seen[key]=encoded
                if row['status']=='duplicate':summary['duplicates']+=1
                if row['status']=='conflict':summary['conflicts']+=1
                if record['profit_mismatch']:summary['warnings']+=1;row['warning']='利润与来源公式不符，保留原报表利润，不擅自覆盖'
            except self.ops.Error as error:row.update(status='invalid',message=error.message);summary['invalid']+=1
            staged.append(row)
        digest=hashlib.sha256(raw).hexdigest();bid=str(uuid.uuid4());db.execute('INSERT INTO import_batches VALUES(?,?,?,?,?,?,?)',(bid,user['id'],filename,digest,json.dumps({'rows':staged,'summary':summary},ensure_ascii=False),'preview',self.ops.clock()))
        return {'id':bid,'filename':filename,'summary':summary,'rows':staged[:50],'preview_note':'仅预览前50行；确认校验覆盖全批次。其他店不纳入，报表利润不是最终净利润。'}
    def mutate(self,db,user,boss,path,value):
        self.ops.require(boss,'只有老板可查看或导入订单明细',403)
        if path=='/business/orders/preview':return self.preview(db,user,value)
        p=path.strip('/').split('/');self.ops.require(len(p)==5 and p[:3]==['business','orders','batches'],'导入接口不存在',404)
        batch=db.execute('SELECT * FROM import_batches WHERE id=?',(p[3],)).fetchone();self.ops.require(batch is not None,'批次不存在',404);payload=json.loads(batch['rows'])
        if p[4]=='confirm':
            self.ops.require(batch['status']=='preview','批次不是待确认状态',409);self.ops.require(payload['summary']['invalid']==0,'存在无效行，请修正文件后重新预览')
            if payload['summary']['warnings']:self.ops.require(value.get('accept_warnings') is True,'请核实利润差异警告后明确确认')
            count=0
            for row in payload['rows']:
                if row['status']=='unmapped':continue
                record=row['record'];encoded=json.dumps(record,sort_keys=True,ensure_ascii=False)
                old=db.execute('SELECT * FROM imported_orders WHERE shop_id=? AND order_ref=?',(row['shop_id'],record['order_ref'])).fetchone()
                if old and old['active'] and old['value']==encoded:continue
                if old and old['active']:self.ops.require(value.get('apply_corrections') is True and value.get('correction_note'),'有订正冲突，请明确核实更正并说明原因',409)
                oid=old['id'] if old else str(uuid.uuid4())
                db.execute('INSERT INTO import_changes(batch_id,order_id,before_value,previous_batch,before_active,after_value) VALUES(?,?,?,?,?,?)',(batch['id'],oid,old['value'] if old else None,old['batch_id'] if old else None,old['active'] if old else 0,encoded))
                db.execute('INSERT INTO imported_orders VALUES(?,?,?,?,?,1) ON CONFLICT(shop_id,order_ref) DO UPDATE SET value=excluded.value,batch_id=excluded.batch_id,active=1',(oid,row['shop_id'],record['order_ref'],encoded,batch['id']));count+=1
            db.execute("UPDATE import_batches SET status='committed' WHERE id=?",(batch['id'],));self.ops.business.event(db,user['id'],'orders_imported',detail={'batch_id':batch['id'],'count':count,'correction_note':value.get('correction_note','')})
            return {'message':'已确认导入，重复订单未增加统计','changed_rows':count,'summary':self.summary(db)}
        if p[4]=='undo':
            self.ops.require(batch['status']=='committed','批次不是可撤销状态',409)
            for change in db.execute('SELECT * FROM import_changes WHERE batch_id=? ORDER BY id DESC',(batch['id'],)).fetchall():
                order=db.execute('SELECT * FROM imported_orders WHERE id=?',(change['order_id'],)).fetchone();self.ops.require(order['batch_id']==batch['id'],'该订单已被后续批次修改，不能覆盖后续历史',409)
                if change['before_value'] is None:db.execute('UPDATE imported_orders SET active=0 WHERE id=?',(order['id'],))
                else:db.execute('UPDATE imported_orders SET value=?,batch_id=?,active=? WHERE id=?',(change['before_value'],change['previous_batch'],change['before_active'],order['id']))
            db.execute("UPDATE import_batches SET status='reverted' WHERE id=?",(batch['id'],));self.ops.business.event(db,user['id'],'orders_import_undone',detail={'batch_id':batch['id']})
            return {'message':'本批次已撤销，版本与原数据仍留审计','summary':self.summary(db)}
        raise self.ops.Error('批次操作不存在',404)
    def summary(self,db):
        totals={};last=None
        for row in db.execute('SELECT o.*,s.alias,s.name FROM imported_orders o JOIN shops s ON s.id=o.shop_id WHERE o.active=1'):
            value=json.loads(row['value']);key=row['shop_id'];item=totals.setdefault(key,{'shop_id':key,'alias':row['alias'],'name':row['name'],'orders':0,'sales_cents':0,'report_profit_cents':0})
            item['orders']+=1;item['sales_cents']+=value['amounts_cents']['销售金额'];item['report_profit_cents']+=value['amounts_cents']['利润'];last=max(last or value['ordered_at'],value['ordered_at'])
        return {'shops':list(totals.values()),'latest_order_time':last,'note':'仅已确认且纳入试点的订单；源报表利润不是最终净利润。原67单/280.87元/1591.95元历史基准未当实时订单导入。'}
