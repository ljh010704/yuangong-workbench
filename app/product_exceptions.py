"""V4 product exception approvals; records decisions without changing external stores."""
import json,uuid
from decimal import Decimal,InvalidOperation
class ProductExceptions:
 def __init__(self,ops):
  self.ops=ops
  with ops.db() as db:
   db.executescript('''CREATE TABLE IF NOT EXISTS product_exceptions(id TEXT PRIMARY KEY,source_task TEXT NOT NULL,shop_id TEXT NOT NULL,employee_id INTEGER NOT NULL,sku TEXT NOT NULL,kind TEXT NOT NULL,status TEXT NOT NULL,request_id TEXT NOT NULL,execution_task TEXT,decision TEXT,created REAL NOT NULL);
   CREATE UNIQUE INDEX IF NOT EXISTS one_open_product_exception ON product_exceptions(shop_id,sku,kind) WHERE status IN ('pending','executing');''')
 def money(self,value,label,required=True,allow_negative=False):
  if value in (None,'') and not required:return None
  try:
   x=Decimal(str(value));self.ops.require(x.is_finite() and (allow_negative or x>=0) and x==x.quantize(Decimal('.01')),label+'必须为非负金额，最多两位小数');return str(x)
  except (InvalidOperation,TypeError,ValueError):raise self.ops.Error(label+'格式不正确',400)
 def create(self,db,user,boss,value):
  self.ops.require(not boss,'由员工报告商品异常',403);uid=user['id'];task=self.ops.task(db,value.get('task_id',''),uid,False)
  daily=self.ops.daily.get(db,task['id']);self.ops.require(daily and daily['kind'] in (3,7) and task['status']=='active','请在当前商品异常或货源任务中提交',409)
  shop=self.ops.business.shop(db,value.get('shop_id'),uid,False,True);self.ops.require(shop['id'] in json.loads(task['shop_ids']),'店铺不属于本次任务',403)
  sku=value.get('sku','');kind=value.get('kind');note=value.get('note','')
  self.ops.require(isinstance(sku,str) and 0<len(sku.strip())<=100,'请填写商品ID')
  sku=sku.strip();self.ops.require(kind in ('low_profit','price_change','presale'),'请选择异常类型')
  self.ops.require(isinstance(note,str) and len(note)<=1000,'说明过长')
  old=db.execute("SELECT id,request_id FROM product_exceptions WHERE shop_id=? AND sku=? AND kind=? AND status IN ('pending','executing')",(shop['id'],sku,kind)).fetchone()
  if old:return {'id':old['id'],'request_id':old['request_id'],'message':'已有同商品待处理事项，请查看原记录'}
  eid=str(uuid.uuid4());detail={'v4_exception':eid,'exception_kind':kind,'product_name':value.get('product_name') or sku,'sku':sku,'order_ref':'','url':'','employee_advice':note,'source':'员工人工填报，实际数据需核实','costs':{'sale_price':None,'purchase_cost':None,'platform_fee':None,'fulfillment_cost':None,'advertising_cost':None}}
  if kind in ('low_profit','price_change'):
   detail['costs']['sale_price']=self.money(value.get('paid'),'买家实付')
   detail['costs']['purchase_cost']=self.money(value.get('purchase'),'采购价格')
   detail['known_fees']=self.money(value.get('known_fees'),'已知必要费用',False)
   detail['reported_profit']=self.money(value.get('reported_profit'),'报表利润',False,True)
   detail['suggested_price']=self.money(value.get('suggested_price'),'建议售价')
  evidence=value.get('evidence_ids',[]);self.ops.daily.validate_evidence(db,task['id'],evidence);detail['evidence_ids']=evidence
  if value.get('image') is not None:
   uploaded=self.ops.mutate(db,user,False,'POST','/tasks/'+task['id']+'/discussion',{'text':'商品异常截图 · '+sku,'images':[value['image']]})
   detail['image_id']=db.execute('SELECT id FROM discussion_images WHERE discussion_id=?',(uploaded['id'],)).fetchone()[0]
  title={'low_profit':'低利润异常','price_change':'货源价格调整申请','presale':'预售商品异常'}[kind]+' · '+sku
  rid=self.ops.request(db,task,'approval',title,detail)
  db.execute('INSERT INTO product_exceptions VALUES(?,?,?,?,?,?,?,?,?,?,?)',(eid,task['id'],shop['id'],uid,sku,kind,'pending',rid,None,None,self.ops.clock()))
  self.ops.event(db,task,uid,'product_exception',task['status'],{'exception_id':eid,'kind':kind})
  return {'id':eid,'request_id':rid,'message':'已提交独立商品异常，当前巡检可继续'}
 def decide(self,db,user,request,value):
  detail=json.loads(request['detail']);exception=db.execute('SELECT * FROM product_exceptions WHERE id=? AND request_id=?',(detail['v4_exception'],request['id'])).fetchone()
  self.ops.require(exception is not None and exception['status']=='pending','商品事项已处理',409)
  decision=value.get('decision');note=value.get('note','')
  self.ops.require(decision in ('approve','reject') and isinstance(note,str) and note.strip(),'请选择审批结果并填写意见')
  self.ops.require(bool(db.execute('SELECT 1 FROM review_views WHERE request_id=? AND user_id=? AND token=?',(request['id'],user['id'],value.get('view_token',''))).fetchone()),'请先查看完整商品资料',403)
  result={'decision':decision,'note':note.strip()}
  if decision=='approve':
   if exception['kind'] in ('low_profit','price_change'):result['final_price']=self.money(value.get('final_price'),'老板最终售价')
   else:
    result['action']=value.get('presale_action');self.ops.require(result['action'] in ('keep','delist','delete'),'请选择保留、下架或删除')
    if result['action']=='delete':
     self.ops.require(value.get('risk_checked') is True and value.get('delete_confirmed') is True,'删除前需人工核实未履约订单并再次确认')
     result.update(risk_checked=True,delete_confirmed=True)
   action=('按老板最终售价 '+result['final_price']+' 人工调整并记录结果' if exception['kind'] in ('low_profit','price_change') else {'keep':'保留并核实商品状态','delist':'人工下架并记录结果','delete':'再次核实未履约订单后人工删除并记录结果'}[result['action']])
   created=self.ops.mutate(db,user,True,'POST','/tasks',{'title':'执行老板商品决定 · '+exception['sku'],'instructions':action+'；本工作台不会自动操作抖店。','employee_id':exception['employee_id'],'shop_ids':[exception['shop_id']],'urgent':False})
   db.execute("UPDATE product_exceptions SET status='executing',execution_task=?,decision=? WHERE id=?",(created['id'],json.dumps(result,ensure_ascii=False),exception['id']))
  else:db.execute("UPDATE product_exceptions SET status='rejected',decision=? WHERE id=?",(json.dumps(result,ensure_ascii=False),exception['id']))
  db.execute("UPDATE requests SET status='resolved',reply=?,decision=?,replied_by=?,replied_at=? WHERE id=?",(note.strip(),decision,user['id'],self.ops.clock(),request['id']))
  self.ops.notify(db,exception['employee_id'],'老板已处理商品异常',note.strip(),'reply','exception-reply:'+exception['id'],exception['source_task'],request['id'])
  self.ops.event(db,dict(db.execute('SELECT * FROM tasks WHERE id=?',(exception['source_task'],)).fetchone()),user['id'],'product_exception_decided',None,{'exception_id':exception['id'],'decision':result})
  return {'id':exception['id'],'message':'决定已保存'+('，员工执行任务已安排' if decision=='approve' else '')}
 def complete(self,db,task_id):
  db.execute("UPDATE product_exceptions SET status='completed' WHERE execution_task=? AND status='executing'",(task_id,))
