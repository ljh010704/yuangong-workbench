"""Incremental manual business workflows. No third-party platform operations or direct engine DB access."""
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation
import json
from pathlib import Path
import sqlite3
import uuid

SCENARIOS = {
 'before_warehouse':[('upstream_apply','到拼多多核实并申请适用的仅退款','upstream_application_at'),('intercept','联系快递拦截或拒收并记录实际结果','intercept_status'),('reconcile','跟踪客户侧与上游退款，分别核实到账','')],
 'at_warehouse':[('upstream_apply','核实并申请拼多多退货退款','upstream_application_at'),('address','将上游退货地址安全交接给中转仓，不在此填写地址','warehouse_address_provided'),('reship','核实中转仓实际寄回及退件运单','reship_tracking'),('reconcile','跟踪上游签收及双侧退款结果','')],
 'in_transit':[('intercept','先联系中转仓尝试拦截返回仓库，未成功前不可记为已拦截','intercept_status'),('destination','核实拒收/回仓/妥投后的实际包裹去向','parcel_destination'),('upstream_apply','按实际去向核实上游适用的退货退款流程','upstream_application_at'),('reconcile','跟踪双侧退款与包裹结果','')],
 'received':[('customer_return','记录客户退件物流，按平台时限处理客户退款','customer_return_tracking'),('receive','在己方收货处核收件数与品相','returned_qty'),('repack','核实是否需要重新包装，登记实际结果','repack_result'),('reship','按上游适用流程返寄并跟踪运单','reship_tracking'),('reconcile','分别核实客户退款及上游到账','')],
 'delivered_after_failed_intercept':[('delivery','更新为客户可能已收货，保存妥投证据','delivery_evidence'),('contact','核实客户诉求和沟通结果','customer_communication'),('decision','有争议升级老板，记录实际平台处理决定','platform_decision'),('reconcile','核实退款、货物流向及实际损失','')],
 'short_return':[('receive','核对购买数量与实际退回件数','returned_qty'),('difference','按事实及平台规则核实退款数量和差额，不默认全退','quantity_difference_reason'),('decision','异常升级老板，记录平台处理决定','platform_decision'),('reconcile','核对双侧退款与独立损失台账','')],
 'damage':[('receive','核对可售与不可售数量，不与客户争执','unsaleable_qty'),('damage','登记货损原因、依据，不把不可售货物假定可正常退回','damage_reason'),('decision','核实平台决定及上游可退情况','platform_decision'),('reconcile','核对退款与单独登记的内部损失','')]
}
STATUS = {'new','processing','wait_upstream','wait_courier','wait_warehouse','wait_customer','employee_review','escalated','closed'}
WAIT = {'wait_upstream','wait_courier','wait_warehouse','wait_customer'}
TEXT_FACTS = {'initial_progress','initial_next_step','logistics_node','upstream_application_result','warehouse_address_proof','return_tracking','return_status','reship_tracking','customer_return_tracking','condition','repack_result','delivery_evidence','customer_communication','platform_decision','quantity_difference_reason','damage_reason','loss_evidence','parcel_destination','refund_proof','upstream_proof','customer_na_reason','upstream_na_reason','unrecovered_reason','close_note'}
BOOL_FACTS = {'warehouse_address_provided'}
INT_FACTS = {'returned_qty','customer_refund_qty','saleable_qty','unsaleable_qty'}
MONEY_FACTS = {'customer_refund_amount','upstream_refund_amount'}
STATE_FACTS = {'purchase_status':{'placed','not_placed','unknown'},'customer_received':{'yes','no','unknown','possible'},'customer_refund_status':{'pending','confirmed','not_applicable'},'upstream_refund_status':{'pending','received','rejected','not_applicable'},'intercept_status':{'unknown','requested','succeeded','failed'}}

class Business:
    def __init__(self,ops):
        self.ops=ops
        with ops.db() as db:
            db.executescript('''
            CREATE TABLE IF NOT EXISTS shop_profiles(shop_id TEXT PRIMARY KEY, enabled INTEGER NOT NULL DEFAULT 1, employee_id INTEGER NOT NULL,start_date TEXT NOT NULL,target INTEGER NOT NULL DEFAULT 500,inventory_count INTEGER,inventory_source TEXT,inventory_at REAL);
            CREATE TABLE IF NOT EXISTS business_templates(id INTEGER PRIMARY KEY CHECK(id=1),value TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS business_tasks(task_id TEXT PRIMARY KEY,kind TEXT NOT NULL,shop_id TEXT,business_key TEXT UNIQUE NOT NULL,due_at REAL,meta TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS aftersale_checks(id TEXT PRIMARY KEY,task_id TEXT UNIQUE NOT NULL,shop_id TEXT NOT NULL,day TEXT NOT NULL,slot TEXT NOT NULL,result TEXT,checked_at REAL,case_id TEXT,UNIQUE(shop_id,day,slot));
            CREATE TABLE IF NOT EXISTS aftersale_cases(id TEXT PRIMARY KEY,task_id TEXT UNIQUE NOT NULL,shop_id TEXT NOT NULL,owner_id INTEGER NOT NULL,order_ref TEXT NOT NULL,application_ref TEXT NOT NULL,kind TEXT NOT NULL,scenario TEXT NOT NULL,original_qty INTEGER NOT NULL,deadline_at REAL NOT NULL,next_check_at REAL,status TEXT NOT NULL,facts TEXT NOT NULL,version INTEGER NOT NULL DEFAULT 1,created REAL NOT NULL,closed_at REAL,UNIQUE(shop_id,application_ref));
            CREATE TABLE IF NOT EXISTS aftersale_steps(id TEXT PRIMARY KEY,case_id TEXT NOT NULL,scenario TEXT NOT NULL,position INTEGER NOT NULL,code TEXT NOT NULL,instruction TEXT NOT NULL,required_fact TEXT NOT NULL,status TEXT NOT NULL DEFAULT 'pending',note TEXT NOT NULL DEFAULT '',actor_id INTEGER,completed_at REAL,UNIQUE(case_id,scenario,code));
            CREATE TABLE IF NOT EXISTS aftersale_costs(id TEXT PRIMARY KEY,case_id TEXT NOT NULL,ref TEXT NOT NULL,kind TEXT NOT NULL,mode TEXT,amount INTEGER NOT NULL,recovered INTEGER,proof TEXT NOT NULL,created REAL NOT NULL,UNIQUE(case_id,ref));
            CREATE TABLE IF NOT EXISTS business_events(id INTEGER PRIMARY KEY,task_id TEXT,case_id TEXT,shop_id TEXT,actor_id INTEGER NOT NULL,action TEXT NOT NULL,detail TEXT NOT NULL,created REAL NOT NULL);
            CREATE INDEX IF NOT EXISTS business_events_shop ON business_events(shop_id,created);
            CREATE INDEX IF NOT EXISTS business_events_task ON business_events(task_id);
            CREATE TABLE IF NOT EXISTS business_alerts(case_id TEXT NOT NULL,alert_key TEXT NOT NULL,created REAL NOT NULL,PRIMARY KEY(case_id,alert_key));
            CREATE TABLE IF NOT EXISTS shop_assignment_history(id INTEGER PRIMARY KEY,shop_id TEXT NOT NULL,previous_employee INTEGER,new_employee INTEGER NOT NULL,actor INTEGER NOT NULL,reason TEXT NOT NULL,changed REAL NOT NULL);
            CREATE TABLE IF NOT EXISTS shop_assignment_schedules(id TEXT PRIMARY KEY,shop_id TEXT NOT NULL,employee_id INTEGER NOT NULL,actor INTEGER NOT NULL,reason TEXT NOT NULL,effective_at REAL NOT NULL,status TEXT NOT NULL,created REAL NOT NULL,error TEXT);
            CREATE TABLE IF NOT EXISTS business_daily(day TEXT PRIMARY KEY,value TEXT NOT NULL,created REAL NOT NULL);
            CREATE TABLE IF NOT EXISTS products(id TEXT PRIMARY KEY,shop_id TEXT NOT NULL,sku TEXT NOT NULL,name TEXT NOT NULL,listed_at REAL NOT NULL,impressions INTEGER,clicks INTEGER,metrics_valid INTEGER NOT NULL DEFAULT 0,metrics_source TEXT NOT NULL,status TEXT NOT NULL DEFAULT 'listed',roi_authorized INTEGER NOT NULL DEFAULT 0,UNIQUE(shop_id,sku));
            CREATE TABLE IF NOT EXISTS first_orders(id TEXT PRIMARY KEY,product_id TEXT UNIQUE NOT NULL,order_ref TEXT NOT NULL,costs TEXT NOT NULL,profit INTEGER,source TEXT NOT NULL,task_id TEXT,created REAL NOT NULL);
            CREATE TABLE IF NOT EXISTS product_sales(product_id TEXT NOT NULL,day TEXT NOT NULL,quantity INTEGER NOT NULL,source TEXT NOT NULL,PRIMARY KEY(product_id,day));
            CREATE TABLE IF NOT EXISTS roi_proposals(id TEXT PRIMARY KEY,product_id TEXT NOT NULL,value TEXT NOT NULL,task_id TEXT NOT NULL,created REAL NOT NULL);
            INSERT OR IGNORE INTO schema_version VALUES(4);
            ''')
            template=json.loads((Path(__file__).resolve().parents[1]/'templates/经营任务.json').read_text())
            db.execute('INSERT OR IGNORE INTO business_templates VALUES(1,?)',(json.dumps(template,ensure_ascii=False),))
            current=json.loads(db.execute('SELECT value FROM business_templates WHERE id=1').fetchone()[0]);merged={**template,**current};db.execute('UPDATE business_templates SET value=? WHERE id=1',(json.dumps(merged,ensure_ascii=False),))
            columns={r[1] for r in db.execute('PRAGMA table_info(shop_profiles)')}
            for name,definition in [('stocking_mode',"TEXT NOT NULL DEFAULT 'auto'"),('stocking_defer_until','TEXT'),('stocking_reason',"TEXT NOT NULL DEFAULT ''"),('startup_enabled','INTEGER NOT NULL DEFAULT 0')]:
                if name not in columns:db.execute('ALTER TABLE shop_profiles ADD COLUMN '+name+' '+definition)
            if 'expected_employee' not in {r[1] for r in db.execute('PRAGMA table_info(shop_assignment_schedules)')}:db.execute('ALTER TABLE shop_assignment_schedules ADD COLUMN expected_employee INTEGER')
            db.execute('INSERT OR IGNORE INTO schema_version VALUES(6)')
            employee=ops.base.config['employees'][0]['id'] if ops.base.config['employees'] else 0
            for row in db.execute('SELECT id FROM shops').fetchall():db.execute('INSERT OR IGNORE INTO shop_profiles(shop_id,employee_id,start_date) VALUES(?,?,?)',(row['id'],employee,self.day()))
        from order_import import OrderImport
        self.orders=OrderImport(ops)
    def day(self,now=None):
        from operations import TZ
        return datetime.fromtimestamp(self.ops.clock() if now is None else now,TZ).date().isoformat()
    def time(self,value,label='时间'):
        from operations import TZ
        try:
            if isinstance(value,str):
                dt=datetime.fromisoformat(value)
                if dt.tzinfo is None:dt=dt.replace(tzinfo=TZ)
                return dt.timestamp()
            if type(value) in (int,float) and 0<value<4102444800:return float(value)
        except (ValueError,OverflowError):pass
        raise self.ops.Error(label+'无效',400)
    def text(self,value,label,maxlen=500):
        self.ops.require(isinstance(value,str) and 0<len(value.strip())<=maxlen,'请填写'+label)
        return value.strip()
    def money(self,value):
        try:
            number=Decimal(str(value));self.ops.require(number.is_finite() and number>=0 and number==number.quantize(Decimal('.01')),'金额需为非负数且最多两位小数')
            return int(number*100)
        except (InvalidOperation,TypeError):raise self.ops.Error('金额格式无效',400)
    def integer(self,value,label,minimum=0):
        self.ops.require(type(value) is int and minimum<=value<=10000000,label+'需为有效整数')
        return value
    def settings(self,db):return json.loads(db.execute('SELECT value FROM business_templates WHERE id=1').fetchone()[0])
    def shop(self,db,sid,uid,boss,active=False):
        r=db.execute('SELECT s.*,p.* FROM shops s JOIN shop_profiles p ON p.shop_id=s.id WHERE s.id=?',(sid,)).fetchone()
        self.ops.require(r is not None,'店铺不存在',404)
        covered=not boss and hasattr(self.ops,'leave') and self.ops.leave.covers(db,uid,sid,self.day())
        self.ops.require(boss or r['employee_id']==uid or covered,'不是本店负责人',403)
        if active:self.ops.require(r['enabled'],'店铺已停用，历史记录保留')
        result=dict(r)
        if covered:result['employee_id']=uid
        return result
    def validate_assignment(self,db,shops,employee):
        for sid in shops:
            row=self.shop(db,sid,0,True,True)
            self.ops.require(row['employee_id']==employee or self.ops.leave.covers(db,employee,sid,self.day()),'任务负责人必须是所选店铺负责人或当天代班人员')
    def event(self,db,uid,action,task=None,case=None,shop=None,detail=None):
        db.execute('INSERT INTO business_events(task_id,case_id,shop_id,actor_id,action,detail,created) VALUES(?,?,?,?,?,?,?)',(task,case,shop,uid,action,json.dumps(detail or {},ensure_ascii=False),self.ops.clock()))
        if task:
            t=dict(db.execute('SELECT * FROM tasks WHERE id=?',(task,)).fetchone());self.ops.event(db,t,uid,action,t['status'],detail)
    def create_task(self,db,key,kind,shops,employee,title,instructions,urgent=False,due=None,meta=None):
        old=db.execute('SELECT task_id FROM business_tasks WHERE business_key=?',(key,)).fetchone()
        if old:return old[0]
        result=self.ops.mutate(db,{'id':0},True,'POST','/tasks',{'title':title,'instructions':instructions+'\n人工核实平台当前规则和时限；工作台不自动操作第三方订单。','employee_id':employee,'shop_ids':shops,'urgent':urgent})
        db.execute('INSERT INTO business_tasks VALUES(?,?,?,?,?,?)',(result['id'],kind,shops[0] if len(shops)==1 else None,key,due,json.dumps(meta or {},ensure_ascii=False)))
        return result['id']
    def case(self,db,cid,uid,boss):
        r=db.execute('SELECT * FROM aftersale_cases WHERE id=?',(cid,)).fetchone();self.ops.require(r is not None,'售后案件不存在',404);c=dict(r)
        shop_ok=uid in [p['employee_id'] for p in db.execute('SELECT employee_id FROM shop_profiles WHERE shop_id=?',(c['shop_id'],)).fetchall()]
        self.ops.require(boss or c['owner_id']==uid or shop_ok,'无权处理该售后案件',403)
        self.shop(db,c['shop_id'],uid,boss or c['owner_id']==uid)
        c['facts']=json.loads(c['facts']);return c
    def case_output(self,db,c):
        c=dict(c);c['facts']=json.loads(c['facts']) if isinstance(c['facts'],str) else c['facts']
        c['steps']=[dict(r) for r in db.execute('SELECT * FROM aftersale_steps WHERE case_id=? AND scenario=? ORDER BY position',(c['id'],c['scenario']))]
        c['costs']=[dict(r) for r in db.execute('SELECT * FROM aftersale_costs WHERE case_id=? ORDER BY created',(c['id'],))]
        c['task_status']=db.execute('SELECT status FROM tasks WHERE id=?',(c['task_id'],)).fetchone()[0]
        c['next_action']=next((s['instruction'] for s in c['steps'] if s['status']=='pending'),'核对退款与费用，提交结案复核')
        customer=c['facts'].get('customer_refund_amount');upstream=c['facts'].get('upstream_refund_amount')
        c['refund_gap']=customer-upstream if customer is not None and upstream is not None else None
        c['shipping_net']=sum(r['amount']-r['recovered'] for r in c['costs'] if r['kind']=='shipping' and r['recovered'] is not None) if all(r['recovered'] is not None for r in c['costs'] if r['kind']=='shipping') else None
        if not any(r['kind']=='shipping' for r in c['costs']):c['shipping_net']=None
        c['recorded_loss']=sum(r['amount'] for r in c['costs'] if r['kind']!='shipping')
        c['note']='退款差额与实际损失分别统计，不能相加重复扣费；未知不等于零。'
        return c
    def save_case(self,db,c,uid,action,detail=None):
        c['version']+=1
        db.execute('UPDATE aftersale_cases SET scenario=?,next_check_at=?,status=?,facts=?,version=?,closed_at=? WHERE id=?',(c['scenario'],c['next_check_at'],c['status'],json.dumps(c['facts'],ensure_ascii=False),c['version'],c['closed_at'],c['id']))
        self.event(db,uid,action,c['task_id'],c['id'],c['shop_id'],{'version':c['version'],'facts':c['facts'],'scenario':c['scenario'],**(detail or {})})
    def add_steps(self,db,c):
        for position,(code,instruction,fact) in enumerate(SCENARIOS[c['scenario']]):db.execute('INSERT OR IGNORE INTO aftersale_steps(id,case_id,scenario,position,code,instruction,required_fact) VALUES(?,?,?,?,?,?,?)',(str(uuid.uuid4()),c['id'],c['scenario'],position,code,instruction,fact))
    def update_facts(self,c,value):
        self.ops.require(isinstance(value,dict),'事实应为对象')
        allowed=TEXT_FACTS|BOOL_FACTS|INT_FACTS|MONEY_FACTS|set(STATE_FACTS)|{'upstream_application_at'}
        self.ops.require(not set(value)-allowed,'包含不支持的事实字段，请勿填入客户姓名、电话或地址')
        for key,v in value.items():
            if key in TEXT_FACTS:self.ops.require(isinstance(v,str) and len(v)<=1000,'事实文字无效')
            elif key in BOOL_FACTS:self.ops.require(type(v) is bool,'事实需为是/否')
            elif key in INT_FACTS:self.integer(v,key)
            elif key in MONEY_FACTS:v=None if v is None else self.money(v)
            elif key in STATE_FACTS:self.ops.require(v in STATE_FACTS[key],'事实状态无效')
            else:v=self.time(v)
            c['facts'][key]=v
        for key in ('returned_qty','customer_refund_qty','saleable_qty','unsaleable_qty'):
            if key in c['facts']:self.ops.require(c['facts'][key]<=c['original_qty'],'数量不能超过原购数量')
        if {'saleable_qty','unsaleable_qty'}<=set(c['facts']):self.ops.require(c['facts']['saleable_qty']+c['facts']['unsaleable_qty']<=c['original_qty'],'可售与不可售数量之和超过原购数量')
    def flag_exception(self,db,c,uid,key,summary):
        if not db.execute('INSERT OR IGNORE INTO business_alerts VALUES(?,?,?)',(c['id'],key,self.ops.clock())).rowcount:return
        task=self.ops.task(db,c['task_id'],uid,True)
        self.ops.request(db,task,'aftersale',summary,{'description':'请查看案件实际记录并给处理意见；审批不代表平台已操作','case_id':c['id']},urgent=True)
        db.execute('UPDATE tasks SET urgent=1 WHERE id=?',(task['id'],))
        if task['status'] not in ('submitted','completed','awaiting_ack'):
            self.ops.transition(db,task,'waiting',uid,'case_wait_boss');self.ops.promote(db,c['owner_id'],task['id'])
        c['status']='escalated';self.save_case(db,c,uid,'case_escalated',{'reason':summary})
    def closure_errors(self,db,c):
        f=c['facts'];errors=[]
        if db.execute("SELECT 1 FROM aftersale_steps WHERE case_id=? AND scenario=? AND status='pending'",(c['id'],c['scenario'])).fetchone():errors.append('当前物流步骤尚未核实完成')
        for side,done in [('customer','confirmed'),('upstream','received')]:
            status=f.get(side+'_refund_status')
            if status not in (done,'not_applicable'):errors.append(('客户' if side=='customer' else '上游')+'退款未结清或尚未登记不适用理由')
            if status==done and (f.get(side+'_refund_amount') is None or not f.get('refund_proof' if side=='customer' else 'upstream_proof')):errors.append('请核实退款金额和凭证')
            if status=='not_applicable' and not f.get(side+'_na_reason'):errors.append('不适用退款需填写依据')
        if f.get('upstream_refund_status')=='not_applicable':
            if f.get('purchase_status') not in ('placed','not_placed'):errors.append('上游退款不适用前需核实是否实际拍单')
            if f.get('purchase_status')=='placed' and not db.execute("SELECT 1 FROM aftersale_costs WHERE case_id=? AND kind='upstream_loss'",(c['id'],)).fetchone():errors.append('已拍单而上游无法退回需单独登记损失金额和依据，不默认已收回')
        if f.get('intercept_status') in ('requested','unknown'):errors.append('拦截结果未确定')
        if f.get('intercept_status')=='failed' and not f.get('parcel_destination'):errors.append('拦截失败需核实最终包裹去向')
        if c['scenario']=='short_return':
            if f.get('returned_qty') is None or f.get('customer_refund_qty') is None or not f.get('quantity_difference_reason') or not f.get('platform_decision'):errors.append('少退需记录数量、退款件数、差额及平台决定')
        if c['scenario']=='damage' and (not f.get('damage_reason') or not f.get('loss_evidence')):errors.append('货损需保存原因和依据')
        if f.get('reship_tracking') and not db.execute("SELECT 1 FROM aftersale_costs WHERE case_id=? AND kind='shipping'",(c['id'],)).fetchone():errors.append('二次返寄需登记实际运费方式和金额，不能默认免费')
        if (c['scenario']=='damage' or f.get('unsaleable_qty',0)>0) and not db.execute("SELECT 1 FROM aftersale_costs WHERE case_id=? AND kind='goods_loss'",(c['id'],)).fetchone():errors.append('请登记货损金额及依据，确认无损失时可明确登记0')
        if f.get('returned_qty') is not None and f['returned_qty']<c['original_qty']:
            if not f.get('quantity_difference_reason') or not f.get('platform_decision'):errors.append('少退需明确差额及实际平台决定')
            if f.get('customer_refund_qty',0)>f['returned_qty'] and not db.execute("SELECT 1 FROM requests WHERE task_id=? AND kind='aftersale' AND status='resolved'",(c['task_id'],)).fetchone():errors.append('退款件数多于实收需升级老板核实')
        if db.execute("SELECT 1 FROM aftersale_costs WHERE case_id=? AND kind='shipping' AND recovered IS NULL",(c['id'],)).fetchone():errors.append('运费理赔结果未核实，不能默认免费')
        if db.execute("SELECT 1 FROM requests WHERE task_id=? AND kind='aftersale' AND status='pending'",(c['task_id'],)).fetchone():errors.append('老板待处理事项未解决')
        return errors
    def before_complete(self,db,task):
        row=db.execute('SELECT * FROM business_tasks WHERE task_id=?',(task['id'],)).fetchone()
        if not row:return
        case_owner=db.execute('SELECT owner_id FROM aftersale_cases WHERE task_id=?',(task['id'],)).fetchone()
        for sid in json.loads(task['shop_ids']):self.shop(db,sid,task['employee_id'],bool(case_owner and case_owner['owner_id']==task['employee_id']))
        if row['kind']=='roi':self.ops.require(db.execute("SELECT 1 FROM requests WHERE task_id=? AND kind='help' AND status='pending'",(task['id'],)).fetchone() is None,'推广建议需老板先回复，不能代替授权决定')
        check=db.execute('SELECT * FROM aftersale_checks WHERE task_id=?',(task['id'],)).fetchone()
        if check:self.ops.require(check['checked_at'] is not None,'请先确认本店已检查无新增，或创建具体售后案件')
        case=db.execute('SELECT * FROM aftersale_cases WHERE task_id=?',(task['id'],)).fetchone()
        if case:
            c=self.case(db,case['id'],task['employee_id'],False);errors=self.closure_errors(db,c);self.ops.require(not errors,'；'.join(errors))
            c['status']='employee_review';self.save_case(db,c,task['employee_id'],'case_submit_close')
    def before_approve(self,db,task):
        case=db.execute('SELECT * FROM aftersale_cases WHERE task_id=?',(task['id'],)).fetchone()
        if case:
            c=self.case(db,case['id'],0,True);errors=self.closure_errors(db,c);self.ops.require(not errors,'；'.join(errors))
            c['status']='closed';c['closed_at']=self.ops.clock();self.save_case(db,c,0,'case_closed')
    def on_reply(self,db,request,decision,uid):
        row=db.execute('SELECT id FROM aftersale_cases WHERE task_id=?',(request['task_id'],)).fetchone()
        if row and not (request['kind']=='completion' and decision=='approve'):
            c=self.case(db,row['id'],uid,True);c['status']='processing';self.save_case(db,c,uid,'case_boss_replied',{'request_id':request['id'],'decision':decision})
    def route_get(self,db,user,boss,path,query):
        uid=user['id'];parts=path.strip('/').split('/')
        if path=='/business/orders':
            self.ops.require(boss,'只有老板可查看订单明细',403)
            return {'summary':self.orders.summary(db),'batches':[dict(r) for r in db.execute('SELECT id,filename,status,created FROM import_batches ORDER BY created DESC LIMIT 30')]}
        if path=='/business':return self.bootstrap(db,uid,boss)
        if len(parts)==4 and parts[:2]==['business','shops'] and parts[3]=='assignments':
            self.ops.require(boss,'只有老板可以查看负责人变更记录',403);self.shop(db,parts[2],uid,True)
            return {'history':[dict(r) for r in db.execute('SELECT * FROM shop_assignment_history WHERE shop_id=? ORDER BY id DESC',(parts[2],))],'scheduled':[dict(r) for r in db.execute('SELECT * FROM shop_assignment_schedules WHERE shop_id=? ORDER BY created DESC',(parts[2],))]}
        if len(parts)==3 and parts[:2]==['business','cases']:
            c=self.case(db,parts[2],uid,boss);out=self.case_output(db,c)
            out['events']=[dict(r) for r in db.execute('SELECT * FROM business_events WHERE case_id=? ORDER BY id',(c['id'],))];out['closure_errors']=self.closure_errors(db,c);return out
        raise self.ops.Error('业务接口不存在',404)
    def mutate(self,db,user,boss,path,value):
        uid=user['id'];parts=path.strip('/').split('/')
        if len(parts)==4 and parts[:2]==['business','shops'] and parts[3]=='schedule':
            self.ops.require(boss,'只有老板可以安排负责人',403);shop=self.shop(db,parts[2],uid,True,True)
            employee=value.get('employee_id');self.ops.require(employee in [e['id'] for e in self.ops.base.config['employees']],'负责人未配置')
            effective=self.time(value.get('effective_at'),'生效时间');self.ops.require(effective>self.ops.clock(),'预约时间必须晚于现在')
            reason=value.get('reason','');self.ops.require(isinstance(reason,str) and len(reason)<=500,'变更原因无效')
            self.ops.require(not db.execute("SELECT 1 FROM shop_assignment_schedules WHERE shop_id=? AND status='pending'",(shop['id'],)).fetchone(),'该店已有待执行的负责人变更',409)
            identifier=str(uuid.uuid4());db.execute('INSERT INTO shop_assignment_schedules(id,shop_id,employee_id,actor,reason,effective_at,status,created,expected_employee) VALUES(?,?,?,?,?,?,?,?,?)',(identifier,shop['id'],employee,uid,reason.strip(),effective,'pending',self.ops.clock(),shop['employee_id']))
            self.event(db,uid,'shop_assignment_scheduled',shop=shop['id'],detail={'schedule_id':identifier,'employee_id':employee,'effective_at':effective,'reason':reason.strip()})
            return {'id':identifier,'message':'负责人变更已预约，到时自动处理；不能交接时会提醒老板'}
        if path.startswith('/business/orders/'):return self.orders.mutate(db,user,boss,path,value)
        if path=='/business/cases':
            shop=self.shop(db,value.get('shop_id'),uid,boss,True)
            application=self.text(value.get('application_ref'),'售后申请内部标识',100)
            old=db.execute('SELECT * FROM aftersale_cases WHERE shop_id=? AND application_ref=?',(shop['id'],application)).fetchone()
            if old:
                self.ops.require(old['order_ref']==value.get('order_ref'),'同一申请标识对应不同订单，请核实',409)
                return {'id':old['id'],'task_id':old['task_id'],'message':'已存在该售后申请，未重复创建'}
            order=self.text(value.get('order_ref'),'订单内部标识',100);kind=self.text(value.get('kind'),'售后类型',100);scenario=value.get('scenario')
            if self.ops.daily.enabled(db):
                self.text(value.get('initial_progress'),'已处理进度',1000);self.text(value.get('initial_next_step'),'下一步',1000)
            wait=value.get('wait_status','')
            self.ops.require(wait=='' or wait in WAIT,'等待对象无效')
            next_check=self.time(value.get('next_check_at'),'下次复查时间') if wait else None
            if wait:self.ops.require(next_check>self.ops.clock(),'复查时间应在未来')
            self.ops.require(scenario in SCENARIOS,'请选择实际物流场景');qty=self.integer(value.get('original_qty',1),'购买数量',1);deadline=self.time(value.get('deadline_at'),'平台截止时间')
            cid=str(uuid.uuid4());tid=self.create_task(db,'case:'+cid,'aftersale_case',[shop['id']],shop['employee_id'],shop['alias']+'店 · 单笔售后处理','核实实际物流节点，按平台当前规则人工处理，客户退款与上游到账分别记录。',value.get('urgent') is True,deadline,{'case_id':cid})
            db.execute('INSERT INTO aftersale_cases(id,task_id,shop_id,owner_id,order_ref,application_ref,kind,scenario,original_qty,deadline_at,status,facts,created) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)',(cid,tid,shop['id'],shop['employee_id'],order,application,kind,scenario,qty,deadline,'new',json.dumps({'purchase_status':'unknown','logistics_node':scenario,'customer_received':'unknown','customer_refund_status':'pending','upstream_refund_status':'pending'}),self.ops.clock()))
            c=self.case(db,cid,uid,boss);raw_facts=value.get('facts',{});self.ops.require(isinstance(raw_facts,dict),'事实应为对象');facts=dict(raw_facts)
            for name in ('initial_progress','initial_next_step'):
                if value.get(name):facts[name]=value[name]
            self.update_facts(c,facts)
            if wait:
                c['status']=wait;c['next_check_at']=next_check;task=self.ops.task(db,tid,uid,True);self.ops.transition(db,task,'waiting',uid,'case_initial_wait',{'next_check_at':next_check})
                self.ops.promote(db,shop['employee_id'],tid)
            self.save_case(db,c,uid,'case_created');self.add_steps(db,c)
            if scenario=='delivered_after_failed_intercept':
                c['facts'].update(intercept_status='failed',parcel_destination='delivered',customer_received='possible');self.save_case(db,c,uid,'case_delivery_reclassified');self.flag_exception(db,c,uid,'intercept_failed','拦截失败且已妥投，请老板核实客户诉求')
            return {'id':cid,'task_id':tid,'message':'售后案件已创建；未操作第三方平台'}
        if len(parts)==4 and parts[:2]==['business','checks'] and parts[3]=='complete':
            check=db.execute('SELECT * FROM aftersale_checks WHERE task_id=?',(parts[2],)).fetchone();self.ops.require(check is not None,'检查任务不存在',404)
            self.shop(db,check['shop_id'],uid,boss);self.ops.require(not boss,'由员工确认检查结果',403)
            result=value.get('result');self.ops.require(result in ('no_new','found'),'请选择检查结果')
            if result=='found':
                case=self.case(db,value.get('case_id'),uid,False);self.ops.require(case['shop_id']==check['shop_id'],'案件必须属于本店')
            db.execute('UPDATE aftersale_checks SET result=?,checked_at=?,case_id=? WHERE id=?',(result,self.ops.clock(),value.get('case_id') if result=='found' else None,check['id']))
            self.ops.mutate(db,user,False,'POST','/tasks/'+parts[2]+'/complete',{'result':'已人工检查本店，无新增' if result=='no_new' else '已发现售后并建立独立案件'})
            self.event(db,uid,'aftersale_check_submitted',task=parts[2],shop=check['shop_id'],detail={'result':result,'slot':check['slot']})
            return {'message':'本店检查已提交，具体案件继续跟踪'}
        if len(parts)==4 and parts[:2]==['business','cases']:
            c=self.case(db,parts[2],uid,boss);self.ops.require(c['status']!='closed','案件已结案，历史不可覆写',409)
            action=parts[3]
            if action=='facts':
                self.ops.require(value.get('version')==c['version'],'案件已更新，请刷新后重试',409)
                self.update_facts(c,value.get('facts',{}))
                scenario=value.get('scenario',c['scenario']);self.ops.require(scenario in SCENARIOS,'物流场景无效')
                if c['facts'].get('intercept_status')=='failed' and c['facts'].get('parcel_destination')=='delivered':scenario='delivered_after_failed_intercept';c['facts']['customer_received']='possible'
                if c['facts'].get('customer_received')=='yes' and scenario in ('before_warehouse','at_warehouse','in_transit'):scenario='received'
                c['scenario']=scenario;self.add_steps(db,c);self.save_case(db,c,uid,'case_facts_updated',{'fields':list(value.get('facts',{})),'scenario':scenario})
                if c['facts'].get('upstream_refund_status')=='rejected':self.flag_exception(db,c,uid,'upstream_rejected','上游拒退，请老板核实处理')
                if c['facts'].get('intercept_status')=='failed':self.flag_exception(db,c,uid,'intercept_failed','售后拦截失败，请老板核实处理')
            elif action=='step':
                self.ops.require(not boss,'步骤事实由负责人核实，老板提供审批意见',403)
                self.ops.require(self.ops.task(db,c['task_id'],uid,False)['status']=='active','请先处理当前任务；该案件目前不是当前任务',409)
                step=db.execute('SELECT * FROM aftersale_steps WHERE id=? AND case_id=? AND scenario=?',(value.get('step_id'),c['id'],c['scenario'])).fetchone();self.ops.require(step is not None,'步骤不存在',404)
                earlier=db.execute("SELECT 1 FROM aftersale_steps WHERE case_id=? AND scenario=? AND position<? AND status='pending'",(c['id'],c['scenario'],step['position'])).fetchone();self.ops.require(earlier is None,'请先核实前一步实际结果')
                f=c['facts'];key=step['required_fact'];self.ops.require(not key or (key in f and f[key] not in (None,'',False)) or (key in INT_FACTS and type(f.get(key)) is int),'请先填写该步骤实际结果')
                if key=='intercept_status':self.ops.require(f.get(key) in ('succeeded','failed'),'联系拦截不等于拦截成功，请核实结果')
                if step['code']=='reconcile':self.ops.require(not self.closure_errors_except_steps(db,c),'请先核实双侧退款、费用和异常')
                note=self.text(value.get('note'),'步骤核实说明')
                db.execute("UPDATE aftersale_steps SET status='done',note=?,actor_id=?,completed_at=? WHERE id=?",(note,uid,self.ops.clock(),step['id']))
                c['status']='processing';self.save_case(db,c,uid,'case_step_done',{'step_id':step['id'],'code':step['code']})
            elif action=='wait':
                self.ops.require(not boss,'由负责人登记等待',403);state=value.get('status');self.ops.require(state in WAIT,'请选择等待对象')
                next_check=self.time(value.get('next_check_at'),'下次复查时间');self.ops.require(next_check>self.ops.clock(),'复查时间应在未来')
                reason=self.text(value.get('reason'),'等待原因');progress=self.text(value.get('progress'),'已做进度')
                self.ops.require(self.ops.task(db,c['task_id'],uid,False)['status']=='active','只有当前案件可以登记等待',409)
                c['status']=state;c['next_check_at']=next_check;task=self.ops.task(db,c['task_id'],uid,False)
                if task['status']=='active':
                    task['progress']=progress;task['pause_reason']=reason;self.ops.transition(db,task,'waiting',uid,'case_wait',{'next_check_at':next_check,'reason':reason});self.ops.promote(db,uid,task['id'])
                self.save_case(db,c,uid,'case_wait',{'reason':reason,'progress':progress,'next_check_at':next_check})
            elif action=='cost':
                self.ops.require(not boss,'由负责人登记实际费用',403);ref=self.text(value.get('ref'),'本笔费用唯一凭据标识',100);kind=value.get('kind');self.ops.require(kind in ('shipping','goods_loss','upstream_loss'),'费用类型无效')
                amount=self.money(value.get('amount'));proof=self.text(value.get('proof'),'费用或损失依据');mode=value.get('mode')
                recovered=None
                if kind=='shipping':
                    self.ops.require(mode in ('pdd_pickup','insurance','self_paid'),'请选择二次退货运费方式')
                    recovered=None if value.get('recovered') is None else self.money(value['recovered']);self.ops.require(recovered is None or recovered<=amount,'理赔/抵扣不可超过这笔运费，其他补偿单独登记')
                else:
                    self.ops.require(value.get('distinct_loss_confirmed') is True,'请确认该笔损失与退款差额、其他损失没有重复计入');recovered=0
                old=db.execute('SELECT * FROM aftersale_costs WHERE case_id=? AND ref=?',(c['id'],ref)).fetchone()
                if old:
                    if (old['kind'],old['amount'],old['recovered'],old['mode'])!=(kind,amount,recovered,mode):
                        self.ops.require(old['kind']==kind and old['amount']==amount and old['mode']==mode and old['recovered'] is None and recovered is not None,'相同费用凭据内容不同，请先核实，不重复记账',409)
                        db.execute('UPDATE aftersale_costs SET recovered=?,proof=? WHERE id=?',(recovered,proof,old['id']));self.save_case(db,c,uid,'insurance_settled',{'ref':ref,'recovered':recovered})
                        return {'message':'已核实理赔，原费用不重复计入'}
                    return {'message':'已有该笔费用，未重复扣费'}
                db.execute('INSERT INTO aftersale_costs VALUES(?,?,?,?,?,?,?,?,?)',(str(uuid.uuid4()),c['id'],ref,kind,mode,amount,recovered,proof,self.ops.clock()));self.save_case(db,c,uid,'case_cost_recorded',{'kind':kind,'ref':ref,'distinct_loss_confirmed':value.get('distinct_loss_confirmed',False)})
            elif action=='escalate':
                note=self.text(value.get('reason'),'升级事实和建议');task=self.ops.task(db,c['task_id'],uid,boss)
                self.ops.request(db,task,'aftersale','售后异常需要老板处理',{'description':note,'case_id':c['id']},urgent=True)
                db.execute('UPDATE tasks SET urgent=1 WHERE id=?',(task['id'],))
                if task['status'] not in ('submitted','completed','awaiting_ack'):
                    self.ops.transition(db,task,'waiting',uid,'case_wait_boss');self.ops.promote(db,c['owner_id'],task['id'])
                c['status']='escalated';self.save_case(db,c,uid,'case_escalated',{'reason':note})
            elif action=='close':
                self.ops.require(not boss,'员工提交，老板最终验收',403)
                self.ops.mutate(db,user,False,'POST','/tasks/'+c['task_id']+'/complete',{'result':self.text(value.get('note'),'结案核对说明')})
            else:raise self.ops.Error('售后操作不存在',404)
            return {'id':c['id'],'message':'已保存实际记录，未操作第三方平台'}
        return self.operating_mutate(db,user,boss,path,value)
    def closure_errors_except_steps(self,db,c):return [e for e in self.closure_errors(db,c) if e!='当前物流步骤尚未核实完成']
    def operating_mutate(self,db,user,boss,path,v):
        uid=user['id'];p=path.strip('/').split('/')
        if path=='/business/shops':
            self.ops.require(boss,'只有老板可新增店铺',403);alias=self.text(v.get('alias'),'店铺代号',12);name=self.text(v.get('name'),'店铺名称',100)
            self.ops.require(db.execute('SELECT 1 FROM shops WHERE alias=?',(alias,)).fetchone() is None,'店铺代号已存在',409)
            employee=v.get('employee_id');self.ops.require(employee in [e['id'] for e in self.ops.base.config['employees']],'负责人未配置')
            start=self.day(self.time(self.text(v.get('start_date'),'启动日期',10)+'T00:00:00','启动日期'));sid=str(uuid.uuid4())
            startup=v.get('startup_enabled',False);self.ops.require(type(startup) is bool,'新店启动状态无效')
            db.execute('INSERT INTO shops VALUES(?,?,?)',(sid,alias,name));db.execute('INSERT INTO shop_profiles(shop_id,employee_id,start_date,target,startup_enabled) VALUES(?,?,?,?,?)',(sid,employee,start,self.settings(db)['product_target'],int(startup)));self.event(db,uid,'shop_created',shop=sid)
            return {'id':sid,'message':'店铺已新增，无需修改代码'}
        if len(p)==3 and p[:2]==['business','shops']:
            self.ops.require(boss,'只有老板可管理店铺',403);shop=self.shop(db,p[2],uid,True)
            self.ops.require(not set(v)-{'name','enabled','employee_id','assignment_reason','start_date','target','stocking_mode','stocking_defer_until','stocking_reason','startup_enabled'},'未知店铺配置')
            if 'name' in v:db.execute('UPDATE shops SET name=? WHERE id=?',(self.text(v['name'],'店名',100),shop['id']))
            if 'enabled' in v:
                self.ops.require(type(v['enabled']) is bool,'停用状态无效');db.execute('UPDATE shop_profiles SET enabled=? WHERE shop_id=?',(int(v['enabled']),shop['id']))
            if 'target' in v:db.execute('UPDATE shop_profiles SET target=? WHERE shop_id=?',(self.integer(v['target'],'商品参考目标',1),shop['id']))
            if 'start_date' in v:db.execute('UPDATE shop_profiles SET start_date=? WHERE shop_id=?',(self.day(self.time(v['start_date']+'T00:00:00')),shop['id']))
            if 'startup_enabled' in v:
                self.ops.require(type(v['startup_enabled']) is bool,'新店启动状态无效');db.execute('UPDATE shop_profiles SET startup_enabled=? WHERE shop_id=?',(int(v['startup_enabled']),shop['id']))
            if 'stocking_mode' in v:
                self.ops.require(v['stocking_mode'] in ('auto','daily','alternate'),'补品频率无效');db.execute('UPDATE shop_profiles SET stocking_mode=? WHERE shop_id=?',(v['stocking_mode'],shop['id']))
            if 'stocking_defer_until' in v:
                until=None if not v['stocking_defer_until'] else self.day(self.time(v['stocking_defer_until']+'T00:00:00'))
                reason=self.text(v.get('stocking_reason'),'按售后/客服负荷调整的原因') if until else ''
                db.execute('UPDATE shop_profiles SET stocking_defer_until=?,stocking_reason=? WHERE shop_id=?',(until,reason,shop['id']))
            if 'employee_id' in v:
                employee=v['employee_id'];self.ops.require(employee in [e['id'] for e in self.ops.base.config['employees']],'负责人未配置')
                if employee!=shop['employee_id']:
                    reason=v.get('assignment_reason','')
                    self.ops.require(isinstance(reason,str) and len(reason)<=500,'负责人变更原因过长')
                    db.execute('INSERT INTO shop_assignment_history(shop_id,previous_employee,new_employee,actor,reason,changed) VALUES(?,?,?,?,?,?)',(shop['id'],shop['employee_id'],employee,uid,reason.strip(),self.ops.clock()))
                    cross=[dict(r) for r in db.execute("SELECT t.* FROM tasks t JOIN business_tasks b ON b.task_id=t.id WHERE b.kind IN ('purchase','customer') AND t.employee_id=? AND t.status!='completed'",(shop['employee_id'],)) if shop['id'] in json.loads(r['shop_ids'])]
                    self.ops.require(all(len(json.loads(t['shop_ids']))>1 for t in cross),'请先处理旧分组尚未验收的统一拍单/客服任务，再转移最后一家店',409)
                    for task in cross:
                        old_ids=json.loads(task['shop_ids']);new_ids=[s for s in old_ids if s!=shop['id']]
                        db.execute('UPDATE tasks SET shop_ids=? WHERE id=?',(json.dumps(new_ids),task['id']))
                        self.event(db,uid,'unified_scope_changed',task=task['id'],detail={'before_shop_ids':old_ids,'after_shop_ids':new_ids})
                for row in db.execute("SELECT t.* FROM tasks t WHERE t.status!='completed' AND EXISTS(SELECT 1 FROM business_tasks b WHERE b.task_id=t.id AND b.shop_id=?)",(shop['id'],)).fetchall():
                    t=dict(row)
                    if t['status']=='active':self.ops.transition(db,t,'queued',uid,'shop_reassignment')
                    self.ops.event(db,t,uid,'shop_handoff',t['status'],{'shop_id':shop['id'],'previous_employee_id':t['employee_id'],'new_employee_id':employee})
                    db.execute('UPDATE tasks SET employee_id=? WHERE id=?',(employee,t['id']));self.ops.engine_job(db,t['id'],'assign');db.execute("UPDATE requests SET employee_id=? WHERE task_id=? AND status='pending'",(employee,t['id']))
                for case in db.execute("SELECT id,owner_id FROM aftersale_cases WHERE shop_id=? AND status!='closed'",(shop['id'],)).fetchall():
                    self.event(db,uid,'case_shop_handoff',case=case['id'],shop=shop['id'],detail={'previous_employee_id':case['owner_id'],'new_employee_id':employee})
                db.execute("UPDATE aftersale_cases SET owner_id=?,version=version+1 WHERE shop_id=? AND status!='closed'",(employee,shop['id']));db.execute('UPDATE shop_profiles SET employee_id=? WHERE shop_id=?',(employee,shop['id']))
                self.ops.promote(db,shop['employee_id']);self.ops.promote(db,employee)
            self.event(db,uid,'shop_updated',shop=shop['id'],detail=v)
            return {'message':'已更新；停用不删除历史'}
        if path=='/business/templates':
            self.ops.require(boss,'只有老板可调整模板',403);settings=self.settings(db);self.ops.require(not set(v)-set(settings),'未知模板字段')
            settings.update(v)
            for key in ('am_hour','pm_hour','close_hour','selection_hour','listing_hour'):self.ops.require(type(settings[key]) is int and 0<=settings[key]<=23,'模板时间无效')
            for key in ('customer_hours','purchase_hours'):self.ops.require(isinstance(settings[key],list) and settings[key] and all(type(n) is int and 0<=n<=23 for n in settings[key]),'巡检时段无效')
            for key in ('deadline_warning_minutes','product_target','maintenance_interval_days'):self.integer(settings[key],key,1)
            self.ops.require(isinstance(settings['startup_days'],list) and len(settings['startup_days'])==14 and all(isinstance(t,str) and 0<len(t)<=150 for t in settings['startup_days']),'启动模板需14天标题')
            db.execute('UPDATE business_templates SET value=? WHERE id=1',(json.dumps(settings,ensure_ascii=False),));self.event(db,uid,'templates_updated',detail=settings)
            return {'message':'后续生成使用新模板，已有任务和历史保持不变'}
        if path=='/business/generate':
            self.ops.require(boss,'只有老板可触发经营模板',403);self.generate(db);return {'message':'已按当前日期补齐任务，重复触发不重复生成'}
        if len(p)==4 and p[:2]==['business','shops'] and p[3]=='inventory':
            shop=self.shop(db,p[2],uid,boss,True);count=self.integer(v.get('count'),'实际在售数量');source=self.text(v.get('source'),'数据来源')
            db.execute('UPDATE shop_profiles SET inventory_count=?,inventory_source=?,inventory_at=? WHERE shop_id=?',(count,source,self.ops.clock(),shop['id']));self.event(db,uid,'inventory_recorded',shop=shop['id'],detail={'count':count,'source':source})
            return {'message':'已记录实际数量；参考目标不是硬性任务量'}
        if path=='/business/products':
            shop=self.shop(db,v.get('shop_id'),uid,boss,True);sku=self.text(v.get('sku'),'SKU',100);name=self.text(v.get('name'),'商品名',200);listed=self.time(v.get('listed_at'),'上架时间');source=self.text(v.get('source'),'数据来源')
            self.ops.require(listed<=self.ops.clock(),'上架时间不能在未来');valid=v.get('metrics_valid',False);self.ops.require(type(valid) is bool,'数据有效性应明确')
            for key in ('impressions','clicks'):
                if v.get(key) is not None:self.integer(v[key],key)
            pid=str(uuid.uuid4())
            self.ops.require(db.execute('SELECT 1 FROM products WHERE shop_id=? AND sku=?',(shop['id'],sku)).fetchone() is None,'商品SKU已存在',409)
            db.execute('INSERT INTO products(id,shop_id,sku,name,listed_at,impressions,clicks,metrics_valid,metrics_source) VALUES(?,?,?,?,?,?,?,?,?)',(pid,shop['id'],sku,name,listed,v.get('impressions'),v.get('clicks'),int(valid),source));self.event(db,uid,'product_recorded',shop=shop['id'],detail={'product_id':pid})
            return {'id':pid,'message':'已记录人工核实的商品数据'}
        if len(p)==4 and p[:2]==['business','products']:
            row=db.execute('SELECT * FROM products WHERE id=?',(p[2],)).fetchone();self.ops.require(row is not None,'商品不存在',404);product=dict(row);shop=self.shop(db,product['shop_id'],uid,boss);action=p[3]
            if action=='metrics':
                self.ops.require(type(v.get('metrics_valid')) is bool,'请确认数据有效性')
                for key in ('impressions','clicks'):
                    if v.get(key) is not None:self.integer(v[key],key)
                db.execute('UPDATE products SET impressions=?,clicks=?,metrics_valid=?,metrics_source=? WHERE id=?',(v.get('impressions'),v.get('clicks'),int(v['metrics_valid']),self.text(v.get('source'),'来源'),product['id']))
            elif action=='delist':
                self.ops.require(self.ops.clock()-product['listed_at']>=7*86400 and product['metrics_valid'] and product['impressions']==0 and product['clicks']==0,'须满7天且有效数据明确为零曝光、零点击；缺失不等于零')
                self.ops.require(v.get('platform_confirmed') is True,'请先在平台实际下架，再确认；工作台不自动操作')
                self.ops.require(product['status']=='listed','已记录下架，不重复操作',409);db.execute("UPDATE products SET status='delisted' WHERE id=?",(product['id'],))
            elif action=='first-order':
                self.ops.require(db.execute('SELECT 1 FROM first_orders WHERE product_id=?',(product['id'],)).fetchone() is None,'首单已登记，不重复扣费',409)
                costs=v.get('costs');keys={'sale_price','purchase_cost','platform_fee','advertising_cost','fulfillment_cost','commission','service_fee'}
                self.ops.require(isinstance(costs,dict) and set(costs)==keys,'请完整填写成本，未知明确留空')
                included=v.get('included_in_purchase',[]);self.ops.require(isinstance(included,list) and set(included)<=keys-{'sale_price','purchase_cost'},'已含费用归属无效')
                self.ops.require(v.get('allocation_confirmed') is True,'请先核实费用归属，避免拍单软件重复扣费')
                amounts={k:None if x is None else self.money(x) for k,x in costs.items()};profit=None
                if amounts['sale_price'] is not None and amounts['purchase_cost'] is not None and all(amounts[k] is not None or k in included for k in keys-{'sale_price','purchase_cost'}):profit=amounts['sale_price']-sum(x for k,x in amounts.items() if k!='sale_price' and k not in included and x is not None)
                tid=None
                if profit is None or profit<300:
                    tid=self.create_task(db,'first-order:'+product['id'],'first_order',[shop['id']],shop['employee_id'],shop['alias']+'店 · 首单利润核查','完整核实成本；利润低于3元由老板决定，员工不得擅自调价。')
                    task=self.ops.task(db,tid,uid,True)
                    detail={'product_name':product['name'],'sku':product['sku'],'employee_advice':self.text(v.get('advice'),'员工建议'),'costs':{k:costs[k] for k in ('sale_price','purchase_cost','platform_fee','advertising_cost','fulfillment_cost')},'all_costs':costs,'included_in_purchase':included,'calculated_profit_cents':profit,'source':'员工核实首单，未知不等于零'}
                    self.ops.request(db,task,'approval','首单利润不足3元或成本待核实',detail)
                    self.ops.transition(db,task,'waiting',uid,'first_order_review');self.ops.promote(db,shop['employee_id'],tid)
                db.execute('INSERT INTO first_orders VALUES(?,?,?,?,?,?,?,?)',(str(uuid.uuid4()),product['id'],self.text(v.get('order_ref'),'首单内部标识',100),json.dumps({'costs':costs,'included_in_purchase':included}),profit,self.text(v.get('source'),'首单来源'),tid,self.ops.clock()))
                self.event(db,uid,'first_order_recorded',task=tid,shop=shop['id'],detail={'product_id':product['id'],'profit_cents':profit})
                return {'message':'已登记首单'+('，已提交老板核查' if tid else ''),'profit_cents':profit,'task_id':tid}
            elif action=='sales':
                day=self.day(self.time(self.text(v.get('day'),'观察日期',10)+'T00:00:00'));self.ops.require(day<=self.day(),'不能填写未来出单数据')
                qty=self.integer(v.get('quantity'),'当日出单件数');source=self.text(v.get('source'),'出单数据来源')
                db.execute('INSERT INTO product_sales VALUES(?,?,?,?) ON CONFLICT(product_id,day) DO UPDATE SET quantity=excluded.quantity,source=excluded.source',(product['id'],day,qty,source))
            elif action=='roi-authorize':
                self.ops.require(boss,'单商品计划只能由老板授权',403);self.ops.require(type(v.get('enabled')) is bool,'授权状态无效');db.execute('UPDATE products SET roi_authorized=? WHERE id=?',(int(v['enabled']),product['id']))
            elif action=='roi-propose':
                self.ops.require(not self.ops.daily.enabled(db),'V4中广告投放及评估由老板本人处理',403)
                self.ops.require(product['roi_authorized'],'老板尚未授权评估该商品的推广计划',403)
                advice=self.text(v.get('advice'),'商品推广建议')
                tid=self.create_task(db,'roi:'+str(uuid.uuid4()),'roi',[shop['id']],shop['employee_id'],shop['alias']+'店 · 单商品ROI建议','仅评估单商品ROI=10的建议，不代表全店托管或自动投放。')
                task=self.ops.task(db,tid,uid,True);self.ops.request(db,task,'help','单商品推广建议待老板决定',{'description':advice,'product_id':product['id'],'roi':10,'automatic_advertising':False})
                db.execute('INSERT INTO roi_proposals VALUES(?,?,?,?,?)',(str(uuid.uuid4()),product['id'],json.dumps({'roi':10,'advice':advice,'automatic':False}),tid,self.ops.clock()))
            else:raise self.ops.Error('经营操作不存在',404)
            self.event(db,uid,'product_'+action,shop=shop['id'],detail={'product_id':product['id'],'values':v})
            return {'message':'已记录实际人工操作或建议；未操作平台订单/价格/广告'}
        raise self.ops.Error('业务接口不存在',404)
    def generate(self,db):
        if hasattr(self.ops,'daily') and self.ops.daily.enabled(db):return
        from operations import TZ
        now=self.ops.clock();day=self.day();date=datetime.fromisoformat(day).date();settings=self.settings(db);work=self.ops.settings(db)
        if date.weekday() not in work['workdays']:return
        shops=[dict(r) for r in db.execute('SELECT s.*,p.* FROM shops s JOIN shop_profiles p ON p.shop_id=s.id WHERE p.enabled=1 ORDER BY s.alias') if r['start_date']<=day]
        def at(hour):return datetime.combine(date,datetime.min.time(),TZ).replace(hour=hour).timestamp()
        plan_active=bool(db.execute('SELECT 1 FROM task_plan_batches WHERE active=1').fetchone())
        for shop in shops:
            for slot,hour in ([('pm',settings['pm_hour'])] if plan_active else [('am',settings['am_hour']),('pm',settings['pm_hour'])]):
                if now<at(hour):continue
                key='check:'+day+':'+shop['id']+':'+slot
                tid=self.create_task(db,key,'aftersale_check',[shop['id']],shop['employee_id'],shop['alias']+'店 · '+('下午售后复查' if slot=='pm' else '逐店售后检查'),'进入本店抖店后台售后入口，核实待处理申请与平台显示截止时间；无新增可提交检查，有售后另建案件，不能代替结案。',due=at(hour),meta={'day':day,'slot':slot})
                db.execute('INSERT OR IGNORE INTO aftersale_checks(id,task_id,shop_id,day,slot) VALUES(?,?,?,?,?)',(str(uuid.uuid4()),tid,shop['id'],day,slot))
            if plan_active:continue
            age=(date-datetime.fromisoformat(shop['start_date']).date()).days+1
            interval=1 if shop['stocking_mode']=='daily' or (shop['stocking_mode']=='auto' and (shop['inventory_count'] is None or shop['inventory_count']<shop['target']) and age<=14) else settings['maintenance_interval_days']
            deferred=bool(shop['stocking_defer_until'] and shop['stocking_defer_until']>=day)
            if not deferred and (age-1)%interval==0:
                for kind,hour,title in [('selection',settings['selection_hour'],'逐店选品与核价'),('listing',settings['listing_hour'],'逐店上架核对')]:
                    if now>=at(hour):self.create_task(db,kind+':'+shop['id']+':'+day,kind,[shop['id']],shop['employee_id'],shop['alias']+'店 · '+title,'按实际工作量人工处理；先保障售后、客服与履约，不以数量代替成果。',due=at(hour))
            if now>=at(settings['am_hour']):
                if age<=14:self.create_task(db,'startup:'+shop['id']+':'+str(age),'startup',[shop['id']],shop['employee_id'],shop['alias']+'店 · 第'+str(age)+'天 '+settings['startup_days'][age-1],'逐店核实并记录成果；日常拍单、客服、售后始终保留。',meta={'day':age})
                elif not deferred and (age-15)%settings['maintenance_interval_days']==0:self.create_task(db,'maintenance:'+shop['id']+':'+day,'maintenance',[shop['id']],shop['employee_id'],shop['alias']+'店 · 长期选品与上架维护','按实际售后与客服负荷弹性补品；目标约500件，不硬追数量。第15天不代表已达目标。')
        for employee in (set() if plan_active else {s['employee_id'] for s in shops}):
            owned=[s['id'] for s in shops if s['employee_id']==employee]
            for kind,hours,title,instruction in [('purchase',settings['purchase_hours'],'跨店统一拍单','在统一拍单软件检查本组各店待拍订单，优先平台发货时限；不要按三店重复打卡。'),('customer',settings['customer_hours'],'跨店客服巡检','集中检查本组店铺客服，工作中持续关注；有紧急客服由遇到问题或老板派发紧急任务插队。')]:
                for hour in sorted(set(hours)):
                    if now>=at(hour):self.create_task(db,kind+':'+day+':'+str(employee)+':'+str(hour),kind,owned,employee,title+' '+str(hour)+'点',instruction,due=at(hour))
        if now>=at(settings['close_hour']):db.execute('INSERT OR IGNORE INTO business_daily VALUES(?,?,?)',(day,json.dumps(self.summary(db,0,True),ensure_ascii=False),now))
    def tick(self,db):
        if not self.ops.base.config.get('business_enabled'):return
        for scheduled in db.execute("SELECT * FROM shop_assignment_schedules WHERE status='pending' AND effective_at<=? ORDER BY effective_at,id",(self.ops.clock(),)).fetchall():
            db.execute('SAVEPOINT scheduled_assignment')
            try:
                current=self.shop(db,scheduled['shop_id'],scheduled['actor'],True,True)
                self.ops.require(scheduled['expected_employee'] is not None and current['employee_id']==scheduled['expected_employee'],'负责人已变化，请重新确认预约',409)
                self.mutate(db,{'id':scheduled['actor']},True,'/business/shops/'+scheduled['shop_id'],{'employee_id':scheduled['employee_id'],'assignment_reason':scheduled['reason']})
            except self.ops.Error as error:
                db.execute('ROLLBACK TO scheduled_assignment');db.execute('RELEASE scheduled_assignment')
                db.execute("UPDATE shop_assignment_schedules SET status='blocked',error=? WHERE id=?",(str(error)[:500],scheduled['id']))
                for boss in self.ops.base.config['supervisor_ids']:self.ops.notify(db,boss,'店铺负责人预约变更未执行','请检查未结事项与交接安排。','request','shop-assignment-blocked:'+scheduled['id']+':'+str(boss))
            else:
                db.execute('RELEASE scheduled_assignment');db.execute("UPDATE shop_assignment_schedules SET status='applied' WHERE id=?",(scheduled['id'],))
        if not self.ops.daily.enabled(db):self.generate(db)
        now=self.ops.clock();settings=self.settings(db)
        for row in db.execute("SELECT * FROM aftersale_cases WHERE status!='closed'").fetchall():
            c=dict(row);c['facts']=json.loads(c['facts']);task=self.ops.task(db,c['task_id'],0,True)
            if c['next_check_at'] is not None and c['next_check_at']<=now and c['status'] in WAIT:
                old_due=c['next_check_at'];c['next_check_at']=None;c['status']='processing';self.save_case(db,c,0,'case_recheck_due')
                self.ops.notify(db,c['owner_id'],'售后到复查时间','请进入工作台核实下一步','dispatch','case-recheck:'+c['id']+':'+str(old_due),c['task_id'])
                if task['status']=='waiting':self.ops.transition(db,task,'queued',0,'case_recheck_due');self.ops.promote(db,c['owner_id'])
            if c['deadline_at']-now<=settings['deadline_warning_minutes']*60:
                key='deadline:'+str(c['deadline_at'])
                if db.execute('INSERT OR IGNORE INTO business_alerts VALUES(?,?,?)',(c['id'],key,now)).rowcount:
                    db.execute('UPDATE tasks SET urgent=1 WHERE id=?',(task['id'],));task['urgent']=1
                    self.ops.request(db,task,'aftersale','售后临近平台时效，请老板处理',{'description':'请核实平台截止时间和下一步，不能假定已退款或拦截成功。','case_id':c['id']},urgent=True)
                    from operations import next_work
                    can_work=next_work(now,self.ops.settings(db))<=now
                    actionable=task['status'] not in ('submitted','completed','awaiting_ack') and task['eligible_at']<=now and can_work
                    if actionable:
                        active=db.execute("SELECT * FROM tasks WHERE employee_id=? AND status='active'",(c['owner_id'],)).fetchone()
                        interrupted=False
                        if active and active['id']!=task['id'] and not self.ops.protected_current(db,active):
                            t=dict(active);t['interrupted_by']=task['id'];self.ops.transition(db,t,'interrupted',0,'case_deadline_interrupt')
                            interrupted=True
                        if task['status']!='active':self.ops.transition(db,task,'queued',0,'case_deadline_due')
                        c['status']='escalated';self.ops.promote(db,c['owner_id'])
                    self.save_case(db,c,0,'case_deadline_escalated',{'employee_interrupted':interrupted if actionable else False})

    def access_filter(self,uid,boss):
        if boss:return '',()
        return ' WHERE (p.employee_id=? OR EXISTS (SELECT 1 FROM leave_coverages c WHERE c.shop_id=p.shop_id AND c.day=? AND c.cover_employee_id=?))',(uid,self.day(),uid)
    def summary(self,db,uid,boss):
        filter_sql,filter_args=self.access_filter(uid,boss);args=() if boss else (uid,)
        rows=[]
        for s in db.execute('SELECT s.*,p.* FROM shops s JOIN shop_profiles p ON p.shop_id=s.id'+filter_sql,filter_args):
            sid=s['id'];checks=[dict(r) for r in db.execute("SELECT c.*,t.status AS task_status FROM aftersale_checks c JOIN tasks t ON t.id=c.task_id WHERE c.shop_id=? AND c.day=? AND t.status!='archived' ORDER BY slot",(sid,self.day()))]
            for daily in db.execute("SELECT d.*,t.status AS task_status FROM daily_work_tasks d JOIN tasks t ON t.id=d.task_id WHERE d.day=? AND d.kind=2 AND t.status!='archived'",(self.day(),)).fetchall():
                value=json.loads(daily['result']) if daily['result'] else {}
                item=next((x for x in value.get('shops',[]) if x.get('shop_id')==sid),None)
                if item:checks.append({'task_id':daily['task_id'],'shop_id':sid,'day':daily['day'],'slot':'am','result':item.get('result'),'checked_at':daily['submitted'],'task_status':daily['task_status']})
                afternoon=db.execute('SELECT * FROM daily_afternoon_checks WHERE task_id=? AND shop_id=?',(daily['task_id'],sid)).fetchone()
                if afternoon:checks.append({**dict(afternoon),'day':daily['day'],'slot':'pm','task_status':daily['task_status']})
            open_count=db.execute("SELECT COUNT(*) FROM aftersale_cases WHERE shop_id=? AND status!='closed'",(sid,)).fetchone()[0]
            costs=db.execute('SELECT COALESCE(SUM(c.amount),0) FROM aftersale_costs c JOIN aftersale_cases a ON a.id=c.case_id WHERE a.shop_id=? AND c.kind!=\'shipping\'',(sid,)).fetchone()[0]
            start=self.time(self.day()+'T00:00:00');closed=db.execute('SELECT COUNT(*) FROM aftersale_cases WHERE shop_id=? AND closed_at>=? AND closed_at<?',(sid,start,start+86400)).fetchone()[0]
            rows.append({'closed_today':closed,'stocking_defer_until':s['stocking_defer_until'],'stocking_reason':s['stocking_reason'],'shop_id':sid,'alias':s['alias'],'name':s['name'],'enabled':bool(s['enabled']),'checks':checks,'open_cases':open_count,'recorded_loss_cents':costs,'inventory_count':s['inventory_count'],'target_reference':s['target'],'inventory_note':'未提供实际在售数量' if s['inventory_count'] is None else ('优先按工作量补品，非硬性数量目标' if s['inventory_count']<s['target'] else '可弹性维护、隔天上新')})
        tasks=[dict(r) for r in db.execute("SELECT b.*,t.status,t.employee_id,t.created FROM business_tasks b JOIN tasks t ON t.id=b.task_id WHERE t.status!='archived'"+('' if boss else ' AND t.employee_id=?'),args)]
        products=[dict(r) for r in db.execute('SELECT g.id FROM products g JOIN shop_profiles p ON p.shop_id=g.shop_id'+filter_sql,filter_args)]
        today=datetime.fromisoformat(self.day()).date();needed=[str(today-timedelta(days=i)) for i in (0,1)];known=0;continuous=0
        for product in products:
            observed={r['day']:r['quantity'] for r in db.execute('SELECT day,quantity FROM product_sales WHERE product_id=?',(product['id'],))}
            if all(d in observed for d in needed):known+=1;continuous+=int(all(observed[d]>0 for d in needed))
        metrics={'verified_continuous_products':continuous if known else None,'known_products':known,'unknown_products':len(products)-known,'definition':'连续2个自然日均有已核实出单记录；缺少任何一天标记未知，不把任务量当经营成果'}
        tasks=[t for t in tasks if self.day(t['created'])==self.day()]
        owned={s['shop_id'] for s in rows};risks=[{'case_id':r['id'],'shop_id':r['shop_id'],'deadline_at':r['deadline_at'],'status':r['status']} for r in db.execute("SELECT * FROM aftersale_cases WHERE status!='closed' AND deadline_at<=? ORDER BY deadline_at",(self.ops.clock()+self.settings(db)['deadline_warning_minutes']*60,)) if r['shop_id'] in owned]
        approvals=db.execute("SELECT COUNT(*) FROM requests WHERE status='pending'"+('' if boss else ' AND employee_id=?'),args).fetchone()[0]
        return {'date':self.day(),'risks':risks,'pending_requests':approvals,'operating_metrics':metrics,'shops':rows,'task_counts':{kind:{state:sum(t['kind']==kind and t['status']==state for t in tasks) for state in ('queued','active','waiting','paused','submitted','completed')} for kind in ('purchase','customer','startup','maintenance','first_order','selection','listing','aftersale_check','aftersale_case')},'note':'任务执行数据与人工经营数据分开；退款差额不直接等于损失；未提供数据不等于零。','continuous_sales_note':'按逐商品人工记录或含SKU的授权来源观察；13列订单报表没有SKU，不能据此推算持续出单商品。'}
    def trends(self,db,uid,boss,days):
        today=datetime.fromisoformat(self.day()).date();daily={str(today-timedelta(days=i)):{'date':str(today-timedelta(days=i)),'checks_submitted':0,'cases_created':0,'cases_closed':0,'escalations':0,'selection_submitted':0,'listing_submitted':0,'purchase_submitted':0,'customer_submitted':0,'delisted':0,'waits':0} for i in range(days-1,-1,-1)}
        owned={r['shop_id'] for r in db.execute('SELECT shop_id FROM shop_profiles'+('' if boss else ' WHERE employee_id=?'),() if boss else (uid,))}
        for e in db.execute('SELECT * FROM business_events'):
            if e['shop_id'] not in owned and not (boss or (e['task_id'] and db.execute('SELECT 1 FROM tasks WHERE id=? AND employee_id=?',(e['task_id'],uid)).fetchone())):continue
            row=daily.get(self.day(e['created']))
            key={'aftersale_check_submitted':'checks_submitted','case_created':'cases_created','case_closed':'cases_closed','case_escalated':'escalations','case_deadline_escalated':'escalations','product_delist':'delisted','case_wait':'waits'}.get(e['action'])
            if row is not None and key:row[key]+=1
        for e in db.execute("SELECT e.created,b.kind,t.employee_id FROM events e JOIN business_tasks b ON b.task_id=e.task_id JOIN tasks t ON t.id=e.task_id WHERE e.action='complete'"):
            if not boss and e['employee_id']!=uid:continue
            row=daily.get(self.day(e['created']));key=e['kind']+'_submitted'
            if row is not None and key in row:row[key]+=1
        products=[dict(r) for r in db.execute('SELECT g.id,g.listed_at FROM products g JOIN shop_profiles p ON p.shop_id=g.shop_id'+('' if boss else ' WHERE p.employee_id=?'),() if boss else (uid,))]
        observations={p['id']:{r['day']:r['quantity'] for r in db.execute('SELECT day,quantity FROM product_sales WHERE product_id=?',(p['id'],))} for p in products}
        for day,row in daily.items():
            previous=str(datetime.fromisoformat(day).date()-timedelta(days=1));known=0;qualified=0;eligible=[p for p in products if self.day(p['listed_at'])<=day]
            for product in eligible:
                values=observations[product['id']]
                if day in values and previous in values:known+=1;qualified+=int(values[day]>0 and values[previous]>0)
            row['continuous_products']=qualified if known else None;row['unknown_products']=len(eligible)-known
        values=list(daily.values());comparable=bool(values and values[0]['continuous_products'] is not None and values[-1]['continuous_products'] is not None and values[0]['unknown_products']==values[-1]['unknown_products']==0)
        return {'daily':values,'comparable_continuous_growth':values[-1]['continuous_products']-values[0]['continuous_products'] if comparable else None,'note':'执行事件与人工经营观察分开；连续出单按连续2自然日的已核实SKU记录，缺失不作0。上架核对提交次数不是实际新增商品数量；不完整覆盖时不计算可比增长。'}
    def bootstrap(self,db,uid,boss):
        cases=[]
        case_where='' if boss else ' WHERE shop_id IN (SELECT shop_id FROM shop_profiles WHERE employee_id=?) OR owner_id=?'
        case_args=() if boss else (uid,uid)
        for r in db.execute('SELECT * FROM aftersale_cases'+case_where+' ORDER BY deadline_at',case_args):
            try:self.shop(db,r['shop_id'],uid,boss or r['owner_id']==uid)
            except self.ops.Error:continue
            cases.append(self.case_output(db,r))
        filter_sql,filter_args=self.access_filter(uid,boss)
        profiles=[dict(r) for r in db.execute('SELECT s.*,p.* FROM shops s JOIN shop_profiles p ON p.shop_id=s.id'+filter_sql+' ORDER BY s.alias',filter_args)]
        for profile in profiles:
            if not boss and profile['employee_id']!=uid:profile['original_employee_id']=profile['employee_id'];profile['employee_id']=uid
        products=[dict(r) for r in db.execute('SELECT g.* FROM products g JOIN shop_profiles p ON p.shop_id=g.shop_id'+filter_sql,filter_args)]
        for g in products:
            first=db.execute('SELECT profit,source FROM first_orders WHERE product_id=?',(g['id'],)).fetchone();g['first_profit_cents']=first[0] if first else None
            days=[dict(r) for r in db.execute('SELECT * FROM product_sales WHERE product_id=? ORDER BY day',(g['id'],))];g['sales_observations']=days
        return {'shops':profiles,'cases':cases,'products':products,'checks':[dict(r) for r in db.execute('SELECT c.* FROM aftersale_checks c JOIN shop_profiles p ON p.shop_id=c.shop_id'+filter_sql+' ORDER BY c.day DESC,c.slot,c.shop_id',filter_args)],
                'tasks':[dict(r) for r in db.execute("SELECT b.* FROM business_tasks b JOIN tasks t ON t.id=b.task_id WHERE t.status!='archived'"+('' if boss else ' AND t.employee_id=?'),() if boss else (uid,))],
                'templates':self.settings(db),'summary':self.summary(db,uid,boss),'automation':'人工记录，未接入抖店/灵猴/拼多多订单接口','data_source':self.ops.base.config.get('data_source','隔离模拟数据')}
