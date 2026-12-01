"""Employee applications reuse the existing task and owner-acceptance workflow."""
import json
import base64
import binascii
import io
import uuid
import warnings


class EmployeeApplications:
 def __init__(self,ops):
  self.ops=ops
  with ops.db() as db:
   db.executescript('''
   CREATE TABLE IF NOT EXISTS employee_applications(id TEXT PRIMARY KEY,employee_id INTEGER NOT NULL,shop_id TEXT NOT NULL,category TEXT NOT NULL,description TEXT NOT NULL,reference TEXT NOT NULL,suggestion TEXT NOT NULL,state TEXT NOT NULL,decision TEXT NOT NULL DEFAULT '',task_id TEXT,created REAL NOT NULL,updated REAL NOT NULL);
   CREATE TABLE IF NOT EXISTS application_events(id INTEGER PRIMARY KEY,application_id TEXT NOT NULL,actor INTEGER NOT NULL,action TEXT NOT NULL,detail TEXT NOT NULL,created REAL NOT NULL);
   CREATE TABLE IF NOT EXISTS application_images(id TEXT PRIMARY KEY,application_id TEXT NOT NULL,mime TEXT NOT NULL,data BLOB NOT NULL,created REAL NOT NULL);
   CREATE UNIQUE INDEX IF NOT EXISTS application_execution_once ON employee_applications(task_id) WHERE task_id IS NOT NULL;
   ''')
   columns={r[1] for r in db.execute('PRAGMA table_info(employee_applications)')}
   if 'deadline_at' not in columns:db.execute('ALTER TABLE employee_applications ADD COLUMN deadline_at REAL')
   if 'executor_id' not in columns:db.execute('ALTER TABLE employee_applications ADD COLUMN executor_id INTEGER')

 def event(self,db,application,uid,action,detail=None):
  db.execute('INSERT INTO application_events(application_id,actor,action,detail,created) VALUES(?,?,?,?,?)',(application,uid,action,json.dumps(detail or {},ensure_ascii=False),self.ops.clock()))

 def get(self,db,user,boss):
  if boss:rows=db.execute('SELECT a.* FROM employee_applications a ORDER BY a.updated DESC LIMIT 200')
  else:
   scope,args=self.ops.business.access_filter(user['id'],False)
   rows=db.execute('SELECT a.* FROM employee_applications a JOIN shop_profiles p ON p.shop_id=a.shop_id'+scope+' AND a.employee_id=? ORDER BY a.updated DESC LIMIT 200',args+(user['id'],))
  result=[]
  for row in rows:
   item=dict(row);item['images']=[r['id'] for r in db.execute('SELECT id FROM application_images WHERE application_id=? ORDER BY created,id',(item['id'],))];result.append(item)
  return {'applications':result}

 def image(self,db,user,boss,aid,image):
  row=db.execute('SELECT a.employee_id,a.shop_id,i.mime,i.data FROM application_images i JOIN employee_applications a ON a.id=i.application_id WHERE a.id=? AND i.id=?',(aid,image)).fetchone()
  self.ops.require(row is not None,'图片不存在',404);self.ops.require(boss or row['employee_id']==user['id'],'无权查看图片',403)
  self.ops.business.shop(db,row['shop_id'],user['id'],boss)
  return {'mime':row['mime'],'base64':base64.b64encode(row['data']).decode()}

 def save_images(self,db,aid,value):
  images=value.get('images',[]);self.ops.require(isinstance(images,list) and len(images)<=4,'每次最多4张图片');total=0
  from PIL import Image
  for image in images:
   self.ops.require(isinstance(image,dict) and set(image)=={'mime','base64'},'图片格式无效')
   mime=image['mime'];encoded=image['base64'];self.ops.require(mime in ('image/png','image/jpeg','image/webp') and isinstance(encoded,str) and len(encoded)<=1400000,'图片类型或大小无效')
   try:raw=base64.b64decode(encoded,validate=True)
   except (binascii.Error,ValueError):raise self.ops.Error('图片内容无效',400)
   self.ops.require(0<len(raw)<=1048576,'每张图片最大1MB');total+=len(raw);self.ops.require(total<=2097152,'图片总大小不能超过2MB')
   try:
    with warnings.catch_warnings():
     warnings.simplefilter('error',Image.DecompressionBombWarning)
     with Image.open(io.BytesIO(raw)) as parsed:
      self.ops.require(parsed.format=={'image/png':'PNG','image/jpeg':'JPEG','image/webp':'WEBP'}[mime] and parsed.width*parsed.height<=20000000,'图片格式或尺寸无效');parsed.verify()
   except (OSError,ValueError,SyntaxError,Image.DecompressionBombError,Image.DecompressionBombWarning):raise self.ops.Error('图片损坏或尺寸过大',400)
   db.execute('INSERT INTO application_images VALUES(?,?,?,?,?)',(str(uuid.uuid4()),aid,mime,raw,self.ops.clock()))

 def fields(self,db,user,value):
  sid=value.get('shop_id');self.ops.business.shop(db,sid,user['id'],False,True)
  category=value.get('category');self.ops.require(category in ('补货建议','推广建议','无法解决','其他'),'请选择申请类型')
  result=[]
  for key,limit,required in [('description',2000,True),('reference',200,False),('suggestion',2000,False)]:
   v=value.get(key,'');self.ops.require(isinstance(v,str) and len(v)<=limit and (v.strip() or not required),'申请内容格式无效');result.append(v.strip())
  deadline=value.get('deadline_at')
  if deadline:deadline=self.ops.business.time(deadline,'平台截止时间')
  else:deadline=None
  return sid,category,*result,deadline

 def mutate(self,db,user,boss,path,value):
  uid=user['id'];now=self.ops.clock();parts=path.strip('/').split('/')
  if path=='/applications/create':
   self.ops.require(not boss,'请使用员工账号申请',403);sid,category,description,reference,suggestion,deadline=self.fields(db,user,value)
   similar=db.execute("SELECT id FROM employee_applications WHERE employee_id=? AND shop_id=? AND reference=? AND reference!='' AND state IN ('pending','returned','executing') ORDER BY created DESC LIMIT 1",(uid,sid,reference)).fetchone()
   aid=str(uuid.uuid4());db.execute('INSERT INTO employee_applications(id,employee_id,shop_id,category,description,reference,suggestion,state,created,updated,deadline_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)',(aid,uid,sid,category,description,reference,suggestion,'pending',now,now,deadline));self.save_images(db,aid,value);self.event(db,aid,uid,'created')
   for owner in self.ops.base.config['supervisor_ids']:self.ops.notify(db,owner,'员工发起申请','工作台有一项员工申请待处理','request','application:'+aid+':'+str(owner))
   return {'id':aid,'similar':bool(similar),'message':'申请已提交'+('；有同编号在途申请，请核对' if similar else '')}
  self.ops.require(len(parts)==3 and parts[0]=='applications','申请接口不存在',404)
  aid,action=parts[1:];row=db.execute('SELECT * FROM employee_applications WHERE id=?',(aid,)).fetchone();self.ops.require(row is not None,'申请不存在',404)
  if action=='edit':
   self.ops.require(not boss and row['employee_id']==uid,'无权修改申请',403);self.ops.require(row['state']=='returned','只有退回的申请可以补充',409)
   sid,category,description,reference,suggestion,deadline=self.fields(db,user,value)
   db.execute("UPDATE employee_applications SET shop_id=?,category=?,description=?,reference=?,suggestion=?,deadline_at=?,state='pending',updated=? WHERE id=?",(sid,category,description,reference,suggestion,deadline,now,aid));self.save_images(db,aid,value);self.event(db,aid,uid,'resubmit')
   for owner in self.ops.base.config['supervisor_ids']:self.ops.notify(db,owner,'员工已补充申请','工作台有一项申请重新待处理','request','application-resubmit:'+aid+':'+str(now)+':'+str(owner))
   return {'message':'补充内容已提交'}
  if action=='decision':
   self.ops.require(boss,'只有老板可以审批',403);self.ops.require(row['state']=='pending','申请已处理',409)
   decision=value.get('decision');note=value.get('note','');self.ops.require(decision in ('approve','reject','return') and isinstance(note,str) and len(note)<=2000,'审批内容无效')
   self.ops.require(decision=='approve' or bool(note.strip()),'驳回或退回时请填写原因')
   task=None;state={'approve':'executing','reject':'rejected','return':'returned'}[decision]
   if decision=='approve':
    final=value.get('final','');self.ops.require(isinstance(final,str) and bool(final.strip()) and len(final)<=2000,'请填写最终执行要求')
    executor=value.get('employee_id',row['employee_id']);self.ops.require(type(executor) is int,'执行人无效')
    task=self.ops.mutate(db,user,True,'POST','/tasks',{'title':'申请执行 · '+row['category'],'instructions':final.strip(),'employee_id':executor,'shop_ids':[row['shop_id']],'urgent':False})['id']
   else:executor=None
   db.execute('UPDATE employee_applications SET state=?,decision=?,task_id=?,executor_id=?,updated=? WHERE id=?',(state,note.strip(),task,executor,now,aid));self.event(db,aid,uid,decision,{'note':note.strip(),'task_id':task,'executor_id':executor})
   if decision!='approve':self.ops.notify(db,row['employee_id'],'申请有新处理结果','请在工作台查看老板的决定','reply','application-decision:'+aid+':'+str(now),task)
   return {'message':'已保存审批结果','task_id':task}
  raise self.ops.Error('申请接口不存在',404)

 def completed(self,db,task,uid):
  row=db.execute("SELECT id FROM employee_applications WHERE task_id=? AND state='executing'",(task,)).fetchone()
  if row:db.execute("UPDATE employee_applications SET state='completed',updated=? WHERE id=?",(self.ops.clock(),row['id']));self.event(db,row['id'],uid,'execution_accepted')

 def tick(self,db):
  limit=self.ops.clock()+self.ops.business.settings(db)['deadline_warning_minutes']*60
  for row in db.execute("SELECT id,deadline_at,task_id FROM employee_applications WHERE state IN ('pending','returned','executing') AND deadline_at IS NOT NULL AND deadline_at<=?",(limit,)).fetchall():
   for boss in self.ops.base.config['supervisor_ids']:
    self.ops.notify(db,boss,'员工申请临近截止时间','请在员工申请页面核对并安排处理。','request','application-deadline:'+row['id']+':'+str(row['deadline_at'])+':'+str(boss),row['task_id'],urgent=True)
