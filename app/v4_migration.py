"""Preview and explicitly gated cutover of the existing ABC plan; no direct engine DB writes."""
import hashlib,json,uuid
from datetime import datetime,timedelta
from operations import TZ
from daily_work import ABC_GUIDANCE
class Migration:
 def __init__(self,ops):
  self.ops=ops
  with ops.db() as db:db.executescript('''CREATE TABLE IF NOT EXISTS v4_migrations(id TEXT PRIMARY KEY,batch_id TEXT NOT NULL,starts_on TEXT NOT NULL,actor_id INTEGER NOT NULL,created REAL NOT NULL);
   CREATE TABLE IF NOT EXISTS v4_migration_tasks(migration_id TEXT NOT NULL,task_id TEXT NOT NULL,original_status TEXT NOT NULL,action TEXT NOT NULL,PRIMARY KEY(migration_id,task_id));
   CREATE TABLE IF NOT EXISTS v4_carryover_tasks(task_id TEXT NOT NULL,kind INTEGER NOT NULL,PRIMARY KEY(task_id,kind));
   CREATE TABLE IF NOT EXISTS v4_migration_delivery(migration_id TEXT NOT NULL,notification_id TEXT NOT NULL,original_status TEXT NOT NULL,original_error TEXT,PRIMARY KEY(migration_id,notification_id));''')
 def plan(self,db,user,boss,preserve_active=False,preserve_today=False):
  self.ops.require(boss,'只有老板可查看切换预览',403)
  batches=db.execute('SELECT * FROM task_plan_batches WHERE active=1').fetchall();self.ops.require(len(batches)==1,'需要且仅能有一批正在运行的旧计划',409);batch=batches[0]
  rows=[dict(r) for r in db.execute('SELECT t.id,t.title,t.status,t.employee_id,t.eligible_at,t.engine_id,p.source_id,p.day,p.trigger,p.labels FROM task_plan_items p JOIN tasks t ON t.id=p.task_id WHERE p.batch_id=? ORDER BY p.source_id',(batch['id'],))]
  self.ops.require(len(rows)==171,'旧计划数量与核查不符，停止自动切换',409)
  preview=[];blocked=[]
  for r in rows:
   owner=r['employee_id'] in self.ops.base.config['supervisor_ids'];trigger=bool(r['trigger'])
   if owner:action='保留店主任务'
   elif r['status']=='active' and preserve_active:action='保留在办事项，员工继续处理'
   elif r['status']=='queued' and preserve_today and datetime.fromtimestamp(r['eligible_at'],TZ).date()<=datetime.fromtimestamp(self.ops.clock(),TZ).date():action='保留今日待办，员工继续处理'
   elif r['status']=='queued' or (trigger and r['status']=='paused'):action='停止旧日常入口，保留原记录'
   elif r['status'] in ('submitted','completed','archived','retired','covered'):action='保留已发生历史'
   else:action='待人工处理，暂不能自动切换';blocked.append({'source_id':r['source_id'],'title':r['title'],'status':r['status']})
   labels=set(r['labels'].split(','))
   if owner:target='店主事项（保留）'
   elif '履约客服' in labels:target='任务1、2'
   elif '利润控制' in labels:target='任务3、6'
   elif '选品上架' in labels:target='任务4、7'
   elif '复盘记录' in labels:target='任务5'
   elif '当日专项' in labels:target=('任务'+str(ABC_GUIDANCE[r['day']][0])+'阶段事项') if r['day'] in ABC_GUIDANCE else '店主广告决策'
   elif '触发任务' in labels:target='任务3异常审批' if '利润' in r['title'] else '任务1紧急跟进'
   else:target='需人工确认'
   preview.append({**r,'action':action,'target':target})
  old_business=[dict(r) for r in db.execute("SELECT t.id,t.title,t.status,t.eligible_at,b.kind FROM business_tasks b JOIN tasks t ON t.id=b.task_id WHERE b.kind IN ('aftersale_check','purchase','customer','selection','listing','startup','maintenance','roi') AND t.status IN ('queued','active','paused','interrupted','waiting','awaiting_ack') ORDER BY t.id")]
  preserved_business=[]
  for row in old_business:
   if preserve_today and row['kind']=='aftersale_check' and row['status'] in ('queued','active') and datetime.fromtimestamp(row['eligible_at'],TZ).date()<=datetime.fromtimestamp(self.ops.clock(),TZ).date():preserved_business.append(row)
   else:blocked.append({'source_id':'旧经营任务','title':row['title'],'status':row['status']})
  fingerprint=hashlib.sha256(json.dumps({'batch':batch['id'],'rows':rows,'old_business':old_business},sort_keys=True,ensure_ascii=False).encode()).hexdigest()
  counts={}
  for r in preview:counts[r['action']]=counts.get(r['action'],0)+1
  if preserved_business:counts['保留今日售后复查']=len(preserved_business)
  return {'batch_id':batch['id'],'fingerprint':fingerprint,'counts':counts,'blockers':blocked,'rows':preview,'preserved_business':preserved_business,'note':'预览不修改任何任务，已提交审批及历史附件保留。'}
 def apply(self,db,user,boss,value):
  self.ops.require(boss,'只有老板可执行切换',403)
  self.ops.require(self.ops.base.config.get('v4_migration_enabled') is True,'此环境尚未获准执行生产切换',403)
  preserve=value.get('preserve_active',False);today_tasks=value.get('preserve_today',False)
  self.ops.require(type(preserve) is bool and type(today_tasks) is bool and (not today_tasks or preserve),'保留现有任务选项无效')
  plan=self.plan(db,user,boss,preserve,today_tasks);self.ops.require(value.get('fingerprint')==plan['fingerprint'],'任务状态已变化，请重新预览',409)
  self.ops.require(not plan['blockers'],'存在进行中或暂缓事项，请先处理并重新预览',409)
  now=self.ops.clock();today=datetime.fromtimestamp(now,TZ).date();start=value.get('starts_on','')
  try:date=datetime.fromisoformat(start).date()
  except (ValueError,TypeError):raise self.ops.Error('新任务开始日期无效',400)
  self.ops.require(start==date.isoformat() and date>today,'新计划须从明天或之后开始，避免当日重复工作')
  work_end=self.ops.settings(db)['end_hour'];local=datetime.fromtimestamp(now,TZ);self.ops.require(local.hour>=work_end or today_tasks,'请在工作时段结束后切换，或保留今日待办',409)
  mid=str(uuid.uuid4());db.execute('INSERT INTO v4_migrations VALUES(?,?,?,?,?)',(mid,plan['batch_id'],start,user['id'],now))
  for row in plan['preserved_business']:
   db.execute('INSERT INTO v4_migration_tasks VALUES(?,?,?,?)',(mid,row['id'],row['status'],'retain_aftersale_check'))
   db.execute('INSERT OR IGNORE INTO v4_carryover_tasks VALUES(?,2)',(row['id'],))
   self.ops.event(db,dict(db.execute('SELECT * FROM tasks WHERE id=?',(row['id'],)).fetchone()),user['id'],'v4_aftersale_retained',row['status'],{'migration_id':mid})
  for row in plan['rows']:
   if row['action'] in ('保留在办事项，员工继续处理','保留今日待办，员工继续处理'):
    action='retain_active' if row['status']=='active' else 'retain_today'
    db.execute('INSERT INTO v4_migration_tasks VALUES(?,?,?,?)',(mid,row['id'],row['status'],action))
    labels=set(row['labels'].split(','));kinds=set()
    for label,values in [('履约客服',(1,2)),('利润控制',(3,6)),('选品上架',(4,7)),('复盘记录',(5,))]:
     if label in labels:kinds.update(values)
    if '当日专项' in labels and row['day'] in ABC_GUIDANCE:kinds.add(ABC_GUIDANCE[row['day']][0])
    for kind in kinds:db.execute('INSERT OR IGNORE INTO v4_carryover_tasks VALUES(?,?)',(row['id'],kind))
    self.ops.event(db,dict(db.execute('SELECT * FROM tasks WHERE id=?',(row['id'],)).fetchone()),user['id'],'v4_active_retained',row['status'],{'migration_id':mid,'source_id':row['source_id'],'kinds':sorted(kinds)})
    continue
   if row['action']!='停止旧日常入口，保留原记录':continue
   task=dict(db.execute('SELECT * FROM tasks WHERE id=?',(row['id'],)).fetchone());db.execute('INSERT INTO v4_migration_tasks VALUES(?,?,?,?)',(mid,row['id'],row['status'],'retire'))
   if '当日专项' in row['labels'].split(',') and row['day'] in ABC_GUIDANCE:
    day=datetime.fromtimestamp(row['eligible_at'],TZ).date().isoformat();db.execute("INSERT OR IGNORE INTO legacy_employee_stages VALUES(?,?,?,?,'pending',NULL)",(row['id'],row['employee_id'],ABC_GUIDANCE[row['day']][0],day))
   self.ops.transition(db,task,'retired',user['id'],'v4_plan_retired',{'migration_id':mid,'source_id':row['source_id']})
   db.execute("UPDATE engine_outbox SET status='done',last_error='旧日常模板已切换，记录保留' WHERE task_id=? AND status!='done'",(row['id'],))
   for d in db.execute("SELECT d.notification_id,d.status,d.last_error FROM notification_delivery d JOIN notifications n ON n.id=d.notification_id WHERE n.task_id=? AND d.status IN ('pending','retry','blocked')",(row['id'],)).fetchall():
    db.execute('INSERT OR IGNORE INTO v4_migration_delivery VALUES(?,?,?,?)',(mid,d['notification_id'],d['status'],d['last_error']))
    db.execute("UPDATE notification_delivery SET status='cancelled',last_error='旧日常模板已切换' WHERE notification_id=?",(d['notification_id'],))
  db.execute('UPDATE task_plan_batches SET active=0 WHERE id=?',(plan['batch_id'],))
  db.execute('UPDATE daily_work_settings SET enabled=1,starts_on=? WHERE id=1',(start,))
  self.ops.event(db,None,user['id'],'v4_plan_switched',None,{'migration_id':mid,'starts_on':start,'count':plan['counts']})
  return {'message':'旧日常入口已停止，新任务从指定日期开始；原记录和老板任务保留','id':mid,'starts_on':start,'counts':plan['counts']}
