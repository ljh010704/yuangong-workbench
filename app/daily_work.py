"""V4 unified daily tasks, isolated/disabled until an approved migration."""
import json,uuid
from pathlib import Path
from datetime import datetime,timedelta,time as day_time
from operations import TZ

TEMPLATES={
 1:('三店订单、客服及平台通知巡检','检查负责店铺的订单、拍单失败、客户消息和重要平台通知。',['各店待发货及拍单失败已检查','需回复消息已处理或登记','重要平台通知已查看','异常及截止时间已上报'],9),
 2:('三店统一售后巡检与逐笔案件跟进','巡查各店售后；每笔售后独立跟踪。',['各店售后已巡检','每笔申请已登记或关联案件','等待事项已有下次跟进时间','紧急及需决策事项已上报'],10),
 3:('三店商品异常检查及老板审批','检查低利润和预售异常，按商品提交老板决定。',['低利润异常已检查','预售商品异常已检查','异常商品已分别上报','已批准事项有实际执行记录'],11),
 4:('三店商品上架与低效商品替换','按店提交上架结果截图并记录符合条件的低效品下架；实际成功数未核实时留空。',['当天安排的上架已执行','各店截图已登记或说明原因','低效商品符合7天和完整零数据条件','异常与未完成原因已登记'],12),
 7:('三店货源、库存与采购异常','检查缺货和采购价格，先寻找合格货源。',['相关货源及采购异常已检查','可解决的问题已登记结果','需要老板决策的事项已上报','无解问题已有下一步'],14),
 6:('经营数据统计与异常分析','数据可得时核对经营异常，不要求逐单录入。',['已记录数据来源和日期','有数据时核对订单和利润','缺失数据标记待补充','必要异常已上报'],15),
 5:('每日收尾与交接','核对任务和未结事项，补充遗漏。',['当天任务已核对','未完成事项有原因和下一步','售后与审批继续跟踪','当日收尾已确认'],17),
}
ABC_GUIDANCE={
 1:(5,'建立实际可售数量和履约基线，数据不足明确标注。'),
 2:(4,'结合各店实际条件补充商品池并核实低效候选。'),
 3:(7,'核实供应、规格、发货和发布质量异常。'),
 4:(5,'数据可得时整理曝光和点击异常，不编造缺失数据。'),
 5:(4,'按统一供应及利润条件评估选品来源。'),
 6:(5,'数据可得时整理重复成交商品和供应情况。'),
 7:(5,'复用已有记录完成第7天回顾。'),
 8:(4,'结合在售数量和可靠数据维护商品池。'),
 11:(3,'对已发生的价格变更按实际数据复核。'),
 12:(7,'核查供应、库存及食品风险，售后交由独立案件跟进。'),
 13:(5,'复用已有记录整理第14天资料。'),
 14:(5,'根据实际经营数据和未结事项完成阶段总结。')}
STARTUP_GUIDANCE={
 1:(1,'核对店铺资质、类目权限和履约基础；未通过时停止发布并上报。'),
 2:(4,'按合规要求核对首批候选商品、规格和货源，准备成本信息。'),
 3:(4,'资质通过后安排小批量上架并核对商品信息，不设硬性数量。'),
 4:(4,'核查首批商品是否可购买、平台提醒和商品展示错误。'),
 5:(4,'在可取得有效数据时观察商品展示情况，不伪造数据。'),
 6:(3,'有首单时核实已知成本与利润，异常提交老板审批。'),
 7:(5,'复盘首周实际结果，复用已记录数据和未结事项。'),
 8:(4,'核查已满7天商品的有效曝光、点击数据，符合规则时下架。'),
 9:(4,'有条件时比较选品来源，统一核实供应和利润要求。'),
 10:(5,'有可靠数据时记录重复成交商品或未动销原因。'),
 11:(3,'复核商品价格和展示异常，价格调整须先经老板批准。'),
 13:(5,'整理交接清单和订单、发货、售后异常处理方式。'),
 14:(5,'复核14天实际经营及工作结果，提交老板决定后续安排。')}
class DailyWork:
 def __init__(self,ops):
  self.ops=ops
  with ops.db() as db:
   db.executescript('''CREATE TABLE IF NOT EXISTS daily_work_settings(id INTEGER PRIMARY KEY CHECK(id=1),enabled INTEGER NOT NULL DEFAULT 0,optional_analysis INTEGER NOT NULL DEFAULT 0);
   INSERT OR IGNORE INTO daily_work_settings(id,enabled,optional_analysis) VALUES(1,0,0);
   CREATE TABLE IF NOT EXISTS daily_work_tasks(task_id TEXT PRIMARY KEY,employee_id INTEGER NOT NULL,day TEXT NOT NULL,kind INTEGER NOT NULL,result TEXT,submitted REAL,UNIQUE(employee_id,day,kind));
   CREATE TABLE IF NOT EXISTS daily_afternoon_checks(task_id TEXT NOT NULL,shop_id TEXT NOT NULL,result TEXT NOT NULL,case_ids TEXT NOT NULL,checked_at REAL NOT NULL,PRIMARY KEY(task_id,shop_id));
   CREATE TABLE IF NOT EXISTS daily_work_rollovers(task_id TEXT NOT NULL,day TEXT NOT NULL,workdays_late INTEGER NOT NULL,created REAL NOT NULL,PRIMARY KEY(task_id,day));
   CREATE TABLE IF NOT EXISTS daily_work_drafts(task_id TEXT PRIMARY KEY,employee_id INTEGER NOT NULL,content TEXT NOT NULL,updated REAL NOT NULL);
   CREATE TABLE IF NOT EXISTS daily_coverage_links(source_task_id TEXT NOT NULL,cover_task_id TEXT NOT NULL,shop_id TEXT NOT NULL,PRIMARY KEY(source_task_id,shop_id));
   CREATE TABLE IF NOT EXISTS startup_owner_tasks(task_id TEXT PRIMARY KEY,shop_id TEXT NOT NULL,day_number INTEGER NOT NULL,source_id TEXT NOT NULL,UNIQUE(shop_id,day_number));
   CREATE TABLE IF NOT EXISTS startup_employee_stages(id TEXT PRIMARY KEY,shop_id TEXT NOT NULL,day_number INTEGER NOT NULL,kind INTEGER NOT NULL,source_id TEXT NOT NULL,status TEXT NOT NULL,submission_task TEXT,created REAL NOT NULL,UNIQUE(shop_id,day_number));
   CREATE TABLE IF NOT EXISTS legacy_employee_stages(source_task_id TEXT PRIMARY KEY,employee_id INTEGER NOT NULL,kind INTEGER NOT NULL,eligible_day TEXT NOT NULL,status TEXT NOT NULL,submission_task TEXT);''')
   if 'schedule' not in {r[1] for r in db.execute('PRAGMA table_info(daily_work_settings)')}:
    db.execute("ALTER TABLE daily_work_settings ADD COLUMN schedule TEXT NOT NULL DEFAULT '{}'")
   if 'starts_on' not in {r[1] for r in db.execute('PRAGMA table_info(daily_work_settings)')}: db.execute("ALTER TABLE daily_work_settings ADD COLUMN starts_on TEXT NOT NULL DEFAULT ''")
 def settings(self,db):
  row=db.execute('SELECT * FROM daily_work_settings WHERE id=1').fetchone()
  default={str(k):f'{v[3]:02d}:00' for k,v in TEMPLATES.items()}
  return {'enabled':bool(row['enabled']),'optional_analysis':bool(row['optional_analysis']),'schedule':{**default,**json.loads(row['schedule'])},'starts_on':row['starts_on']}
 def set_schedule(self,db,user,boss,value):
  self.ops.require(boss,'只有老板可调整日常时间表',403)
  schedule=value.get('schedule');optional=value.get('optional_analysis')
  self.ops.require(isinstance(schedule,dict) and set(schedule)=={str(x) for x in TEMPLATES} and type(optional) is bool,'请填写全部时间及统计任务设置')
  parsed={}
  for key,text in schedule.items():
   try:
    self.ops.require(isinstance(text,str) and len(text)==5 and text[2]==':','时间格式应为小时:分钟')
    hour,minute=map(int,text.split(':'));self.ops.require(0<=hour<=23 and 0<=minute<=59,'时间无效');parsed[key]=hour*60+minute
   except ValueError:raise self.ops.Error('时间格式无效',400)
  self.ops.require(parsed['5']>=max(parsed[k] for k in parsed if k!='5'),'每日收尾应排在其他日常任务之后')
  db.execute('UPDATE daily_work_settings SET schedule=?,optional_analysis=? WHERE id=1',(json.dumps(schedule),int(optional)))
  today=datetime.fromtimestamp(self.ops.clock(),TZ).date().isoformat()
  for row in db.execute("SELECT d.task_id,d.day,d.kind FROM daily_work_tasks d JOIN tasks t ON t.id=d.task_id WHERE d.day>=? AND t.status='queued'",(today,)).fetchall():
   d=datetime.fromisoformat(row['day']).date();h,m=map(int,schedule[str(row['kind'])].split(':'));due=datetime.combine(d,day_time(h,m),TZ).timestamp();db.execute('UPDATE tasks SET eligible_at=? WHERE id=?',(due,row['task_id']))
  self.ops.event(db,None,user['id'],'daily_schedule_changed',None,{'schedule':schedule,'optional_analysis':optional})
  return {'message':'日常任务时间已更新；当前任务不会因时间变化被跳过'}
 def today_string(self):return datetime.fromtimestamp(self.ops.clock(),TZ).date().isoformat()
 def enabled(self,db):return bool(db.execute('SELECT enabled FROM daily_work_settings WHERE id=1').fetchone()[0])
 def get(self,db,tid):
  row=db.execute('SELECT * FROM daily_work_tasks WHERE task_id=?',(tid,)).fetchone()
  if not row:return None
  value=dict(row);value['criteria']=TEMPLATES[value['kind']][2];value['result']=json.loads(value['result']) if value['result'] else None
  draft=db.execute('SELECT content FROM daily_work_drafts WHERE task_id=?',(tid,)).fetchone();value['draft']=json.loads(draft['content']) if draft else None
  task=db.execute('SELECT shop_ids FROM tasks WHERE id=?',(tid,)).fetchone();value['startup']=[]
  if task:
   current=datetime.fromtimestamp(self.ops.clock(),TZ).date()
   for sid in json.loads(task['shop_ids']):
    profile=db.execute('SELECT start_date,startup_enabled FROM shop_profiles WHERE shop_id=?',(sid,)).fetchone()
    if not profile or not profile['startup_enabled']:continue
    age=(current-datetime.fromisoformat(profile['start_date']).date()).days+1
    for stage in db.execute("SELECT * FROM startup_employee_stages WHERE shop_id=? AND kind=? AND status IN ('pending','submitted') ORDER BY day_number",(sid,value['kind'])):
     if stage['status']=='pending' or stage['submission_task']==tid:value['startup'].append({'id':stage['id'],'shop_id':sid,'day':stage['day_number'],'instruction':STARTUP_GUIDANCE[stage['day_number']][1],'status':stage['status']})
    if age>=15 and value['kind']==4:value['startup'].append({'shop_id':sid,'day':age,'instruction':'已进入长期运营；按实际在售数量、质量与工作量弹性维护。','status':'reference'})
  current_day=datetime.fromtimestamp(self.ops.clock(),TZ).date().isoformat()
  for stage in db.execute("SELECT l.*,p.day AS phase_day FROM legacy_employee_stages l JOIN task_plan_items p ON p.task_id=l.source_task_id WHERE l.employee_id=? AND l.kind=? AND l.eligible_day<=? AND (l.status='pending' OR l.submission_task=?) ORDER BY l.eligible_day",(value['employee_id'],value['kind'],current_day,tid)):
   value['startup'].append({'id':stage['source_task_id'],'stage_type':'legacy','shop_id':None,'day':stage['phase_day'],'instruction':ABC_GUIDANCE[stage['phase_day']][1],'status':stage['status']})
  if value['kind']==2:
   value['afternoon']=[dict(x) for x in db.execute('SELECT shop_id,result,case_ids,checked_at FROM daily_afternoon_checks WHERE task_id=?',(tid,))]
   hour=self.ops.business.settings(db)['pm_hour'];d=datetime.fromisoformat(value['day']).date();value['afternoon_due']=datetime.combine(d,day_time(hour),TZ).timestamp()
  return value
 def generate(self,db):
  if not self.enabled(db):return
  self.ops.require(not db.execute('SELECT 1 FROM task_plan_batches WHERE active=1').fetchone(),'旧计划仍在运行；请先完成经批准的任务切换',409)
  now=self.ops.clock();today=datetime.fromtimestamp(now,TZ).date();settings=self.ops.settings(db)
  starts_on=self.settings(db)['starts_on']
  if starts_on and today.isoformat()<starts_on:return
  if today.weekday() not in settings['workdays']:return
  day=today.isoformat();config=self.settings(db);optional=config['optional_analysis']
  self.generate_startup_stages(db,day)
  profiles=db.execute('SELECT shop_id,employee_id FROM shop_profiles WHERE enabled=1 AND start_date<=? ORDER BY shop_id',(day,)).fetchall()
  assignments={}
  for profile in profiles:
   owner=profile['employee_id'];sid=profile['shop_id']
   if self.ops.leave.is_off(db,owner,day):
    cover=db.execute('SELECT cover_employee_id FROM leave_coverages WHERE day=? AND shop_id=?',(day,sid)).fetchone()
    if not cover:continue
    owner=cover['cover_employee_id']
   assignments.setdefault(owner,[]).append(sid)
  for uid,shops in assignments.items():
   if uid not in [e['id'] for e in self.ops.base.config['employees']] or not shops:continue
   for kind,(title,instruction,criteria,hour) in TEMPLATES.items():
    if kind==6 and not optional:continue
    carry=db.execute("SELECT t.id FROM v4_carryover_tasks c JOIN tasks t ON t.id=c.task_id WHERE c.kind=? AND t.employee_id=? AND t.status IN ('queued','active','paused','interrupted','waiting','awaiting_ack') LIMIT 1",(kind,uid)).fetchone()
    if carry and kind in (3,4,5,6,7):continue
    if carry and kind in (1,2):
     for boss in self.ops.base.config['supervisor_ids']:self.ops.notify(db,boss,'旧巡检尚未完成','请核实实际时效；今天仍需处理订单与售后。','request',f'legacy-critical:{carry["id"]}:{day}:{boss}',carry['id'],urgent=True)
    existing=db.execute('SELECT d.task_id,t.status FROM daily_work_tasks d JOIN tasks t ON t.id=d.task_id WHERE d.employee_id=? AND d.day=? AND d.kind=?',(uid,day,kind)).fetchone()
    if existing:
     if existing['status']=='withdrawn':
      task=dict(db.execute('SELECT * FROM tasks WHERE id=?',(existing['task_id'],)).fetchone());db.execute('UPDATE tasks SET shop_ids=? WHERE id=?',(json.dumps(shops),task['id']));task['pause_reason']='代班重新安排，原记录保留';self.ops.transition(db,task,'queued',0,'daily_coverage_reassigned')
     continue
    outstanding=db.execute("SELECT d.*,t.status FROM daily_work_tasks d JOIN tasks t ON t.id=d.task_id WHERE d.employee_id=? AND d.kind=? AND d.day<? AND t.status IN ('queued','active','paused','interrupted','waiting','awaiting_ack') ORDER BY d.day LIMIT 1",(uid,kind,day)).fetchone()
    if outstanding and kind in (3,4,6,7):
     start=datetime.fromisoformat(outstanding['day']).date();current=start+timedelta(days=1);late=0
     while current<=today:
      if current.weekday() in settings['workdays'] and not self.ops.leave.is_off(db,uid,current.isoformat()):late+=1
      current+=timedelta(days=1)
     if db.execute('INSERT OR IGNORE INTO daily_work_rollovers VALUES(?,?,?,?)',(outstanding['task_id'],day,late,now)).rowcount:
      task=dict(db.execute('SELECT * FROM tasks WHERE id=?',(outstanding['task_id'],)).fetchone());self.ops.event(db,task,0,'daily_rollover',task['status'],{'day':day,'workdays_late':late})
     if late>2:
      for boss in self.ops.base.config['supervisor_ids']:self.ops.notify(db,boss,'普通任务已超过两个工作日','请在工作台查看任务进度并安排处理。','station_alert',f'daily-overdue:{outstanding["task_id"]}:{boss}',outstanding['task_id'])
     continue
    if outstanding and kind in (1,2):
     for boss in self.ops.base.config['supervisor_ids']:self.ops.notify(db,boss,'上一轮订单或售后巡检未完成','请核实实际风险；今天仍须检查。','request',f'daily-critical:{outstanding["task_id"]}:{day}:{boss}',outstanding['task_id'],urgent=True)
    tid=str(uuid.uuid4());h,m=map(int,config['schedule'][str(kind)].split(':'));due=datetime.combine(today,day_time(h,m),TZ).timestamp()
    db.execute('INSERT INTO tasks(id,title,instructions,employee_id,shop_ids,urgent,status,created,eligible_at,source) VALUES(?,?,?,?,?,?,?,?,?,?)',(tid,title,instruction,uid,json.dumps(shops),0,'queued',now,due,'V4按负责人店铺生成的日常任务'))
    db.execute('INSERT INTO daily_work_tasks(task_id,employee_id,day,kind) VALUES(?,?,?,?)',(tid,uid,day,kind))
    task=self.ops.task(db,tid,uid,False);self.ops.event(db,task,0,'daily_created',None,{'day':day,'kind':kind});self.ops.engine_job(db,tid,'create')
  self.link_coverage(db,day)
  self.generate_startup_owners(db,day)
 def generate_startup_stages(self,db,day):
  templates=json.loads((Path(__file__).resolve().parents[1]/'templates/v4_new_shop_startup.json').read_text());today=datetime.fromisoformat(day).date();now=self.ops.clock()
  for profile in db.execute('SELECT * FROM shop_profiles WHERE enabled=1 AND startup_enabled=1').fetchall():
   age=(today-datetime.fromisoformat(profile['start_date']).date()).days+1
   for number in range(1,min(14,age)+1):
    if number not in STARTUP_GUIDANCE:continue
    source=templates[str(number)]['employee'];db.execute("INSERT OR IGNORE INTO startup_employee_stages VALUES(?,?,?,?,?,'pending',NULL,?)",(str(uuid.uuid4()),profile['shop_id'],number,STARTUP_GUIDANCE[number][0],source['source_id'],now))
 def generate_startup_owners(self,db,day):
  templates=json.loads((Path(__file__).resolve().parents[1]/'templates/v4_new_shop_startup.json').read_text())
  now=self.ops.clock();today=datetime.fromisoformat(day).date()
  for profile in db.execute('SELECT s.alias,p.* FROM shop_profiles p JOIN shops s ON s.id=p.shop_id WHERE p.enabled=1 AND p.startup_enabled=1').fetchall():
   age=(today-datetime.fromisoformat(profile['start_date']).date()).days+1
   for number in range(1,min(14,age)+1):
    if db.execute('SELECT 1 FROM startup_owner_tasks WHERE shop_id=? AND day_number=?',(profile['shop_id'],number)).fetchone():continue
    source=templates[str(number)]['owner'];tid=str(uuid.uuid4());uid=self.ops.base.config['supervisor_ids'][0]
    db.execute('INSERT INTO tasks(id,title,instructions,employee_id,shop_ids,urgent,status,created,eligible_at,source) VALUES(?,?,?,?,?,?,?,?,?,?)',(tid,profile['alias']+'店 · 新店第'+str(number)+'天店主决策',source['description'],uid,json.dumps([profile['shop_id']]),0,'queued',now,now,'新店14天阶段 · 店主决策'))
    db.execute('INSERT INTO startup_owner_tasks VALUES(?,?,?,?)',(tid,profile['shop_id'],number,source['source_id']))
    self.ops.event(db,dict(db.execute('SELECT * FROM tasks WHERE id=?',(tid,)).fetchone()),0,'startup_owner_created',None,{'source_id':source['source_id']})
 def startup_decision(self,db,tid,approved):
  db.execute("UPDATE startup_employee_stages SET status=?,submission_task=? WHERE submission_task=? AND status='submitted'",('done' if approved else 'pending',tid if approved else None,tid))
  db.execute("UPDATE legacy_employee_stages SET status=?,submission_task=? WHERE submission_task=? AND status='submitted'",('done' if approved else 'pending',tid if approved else None,tid))
 def owner(self,db,tid):
  row=db.execute('SELECT shop_id,day_number,source_id FROM startup_owner_tasks WHERE task_id=?',(tid,)).fetchone()
  return dict(row) if row else None
 def complete_owner(self,db,user,boss,tid,value):
  self.ops.require(boss,'只有老板能处理店主阶段事项',403);task=self.ops.task(db,tid,user['id'],True)
  self.ops.require(self.owner(db,tid) and task['employee_id']==user['id'] and task['status']=='queued','只能完成本人尚未处理的阶段事项',409)
  result=value.get('result','');self.ops.require(isinstance(result,str) and result.strip(),'请填写实际决定')
  self.ops.transition(db,task,'completed',user['id'],'owner_complete',{'result':result});self.ops.engine_job(db,tid,'complete')
  return {'message':'店主阶段决定已保存'}
 def link_coverage(self,db,day):
  sources=db.execute("SELECT d.*,t.status,t.shop_ids FROM daily_work_tasks d JOIN tasks t ON t.id=d.task_id WHERE d.day=? AND t.status IN ('queued','active','paused','interrupted')",(day,)).fetchall()
  for source in sources:
   uid=source['employee_id']
   if not self.ops.leave.is_off(db,uid,day):continue
   shops=json.loads(source['shop_ids']);links=[]
   for sid in shops:
    coverage=db.execute('SELECT cover_employee_id FROM leave_coverages WHERE day=? AND shop_id=? AND original_employee_id=?',(day,sid,uid)).fetchone()
    if not coverage:links=[];break
    target=db.execute("SELECT d.task_id,t.status,t.shop_ids FROM daily_work_tasks d JOIN tasks t ON t.id=d.task_id WHERE d.employee_id=? AND d.day=? AND d.kind=?",(coverage['cover_employee_id'],day,source['kind'])).fetchone()
    if target is None or target['status'] not in ('queued','active','paused','interrupted') or sid not in json.loads(target['shop_ids']):links=[];break
    links.append((source['task_id'],target['task_id'],sid))
   if len(links)!=len(shops) or not links:continue
   for link in links:db.execute('INSERT OR IGNORE INTO daily_coverage_links VALUES(?,?,?)',link)
   task=dict(db.execute('SELECT * FROM tasks WHERE id=?',(source['task_id'],)).fetchone());task['pause_reason']='已交接，等待代班员工处理及老板验收'
   self.ops.transition(db,task,'handoff',0,'daily_handoff',{'cover_tasks':sorted({x[1] for x in links})})
 def coverage_complete(self,db,cover_task_id):
  sources=[r['source_task_id'] for r in db.execute('SELECT DISTINCT source_task_id FROM daily_coverage_links WHERE cover_task_id=?',(cover_task_id,))]
  for source in sources:
   pending=db.execute("SELECT count(*) FROM daily_coverage_links l JOIN tasks t ON t.id=l.cover_task_id WHERE l.source_task_id=? AND t.status!='completed'",(source,)).fetchone()[0]
   row=db.execute("SELECT * FROM tasks WHERE id=? AND status='handoff'",(source,)).fetchone()
   if not pending and row:
    task=dict(row);self.ops.transition(db,task,'covered',0,'daily_covered',{'source':'代班任务已通过老板验收'})
 def validate_evidence(self,db,tid,evidence):
  self.ops.require(isinstance(evidence,list) and len(evidence)<=4 and all(isinstance(x,str) for x in evidence) and len(set(evidence))==len(evidence),'图片列表无效')
  total=0
  for image in evidence:
   row=db.execute('SELECT length(i.data) AS size FROM discussion_images i JOIN task_discussions d ON d.id=i.discussion_id WHERE i.id=? AND d.task_id=?',(image,tid)).fetchone();self.ops.require(row is not None,'图片不属于本任务');total+=row['size']
  self.ops.require(total<=2*1048576,'截图总大小不能超过2MB')
 def draft(self,db,user,boss,tid,value):
  self.ops.require(not boss,'员工保存自己的任务进度',403);task=self.ops.task(db,tid,user['id'],False);daily=self.get(db,tid)
  self.ops.require(daily is not None and task['status'] in ('queued','active','paused','interrupted'),'当前任务不能保存进度',409)
  items=value.get('shops',[]);note=value.get('note','');self.ops.require(isinstance(note,str) and len(note)<=5000 and isinstance(items,list),'保存内容无效')
  allowed=set(json.loads(task['shop_ids']));self.ops.require(len(items)<=len(allowed) and all(isinstance(x,dict) and x.get('shop_id') in allowed for x in items),'店铺进度无效')
  self.ops.require(len({x['shop_id'] for x in items})==len(items),'店铺重复')
  for item in items:
   image=item.get('image_id')
   if image:self.ops.require(isinstance(image,str) and db.execute('SELECT 1 FROM discussion_images i JOIN task_discussions d ON d.id=i.discussion_id WHERE i.id=? AND d.task_id=?',(image,tid)).fetchone() is not None,'截图须属于本任务')
  evidence=value.get('evidence_ids',[]);self.validate_evidence(db,tid,evidence)
  saved={'shops':items,'note':note}
  if 'evidence_ids' in value:saved['evidence_ids']=evidence
  if 'stage_ids' in value:
   stages=value['stage_ids'];self.ops.require(isinstance(stages,list) and all(isinstance(x,str) for x in stages) and len(set(stages))==len(stages),'阶段进度无效')
   for sid in stages:
    stage=db.execute('SELECT * FROM startup_employee_stages WHERE id=?',(sid,)).fetchone()
    legacy=db.execute('SELECT * FROM legacy_employee_stages WHERE source_task_id=?',(sid,)).fetchone()
    valid=(stage is not None and stage['shop_id'] in allowed and stage['kind']==daily['kind'] and stage['status']=='pending') or (legacy is not None and legacy['employee_id']==user['id'] and legacy['kind']==daily['kind'] and legacy['status']=='pending' and legacy['eligible_day']<=self.today_string())
    self.ops.require(valid,'阶段进度不属于当前任务')
   saved['stage_ids']=stages
  content=json.dumps(saved,ensure_ascii=False);self.ops.require(len(content.encode())<=65536,'进度内容过长')
  db.execute('INSERT INTO daily_work_drafts VALUES(?,?,?,?) ON CONFLICT(task_id) DO UPDATE SET content=excluded.content,updated=excluded.updated',(tid,user['id'],content,self.ops.clock()))
  self.ops.event(db,task,user['id'],'daily_draft_saved',task['status'],{'shop_count':len(items)})
  return {'message':'进度已保存'}
 def afternoon(self,db,user,boss,tid,value):
  self.ops.require(not boss,'员工确认本次售后复查',403);task=self.ops.task(db,tid,user['id'],False);daily=self.get(db,tid)
  self.ops.require(daily is not None and daily['kind']==2 and self.ops.clock()>=daily['afternoon_due'],'尚未到下午售后复查时间',409)
  shops=json.loads(task['shop_ids']);items=value.get('shops',[])
  self.ops.require(isinstance(items,list) and len(items)==len(shops) and all(isinstance(x,dict) for x in items),'请逐店填写下午复查')
  self.ops.require(len({x.get('shop_id') for x in items})==len(shops) and {x.get('shop_id') for x in items}==set(shops),'请确认全部负责店铺')
  for item in items:
   ids=item.get('case_ids',[]);self.ops.require(item.get('checked') is True and item.get('result') in ('no_new','found'),'请选择并确认每家店结果')
   self.ops.require(isinstance(ids,list) and all(isinstance(x,str) for x in ids) and len(set(ids))==len(ids),'案件列表无效')
   for cid in ids:self.ops.require(db.execute('SELECT 1 FROM aftersale_cases WHERE id=? AND shop_id=? AND owner_id=?',(cid,item['shop_id'],user['id'])).fetchone() is not None,'关联的售后案件不属于本店或本人')
   self.ops.require(item['result']!='found' or ids,'发现售后时请先建立或关联案件')
  for item in items:
   db.execute('INSERT INTO daily_afternoon_checks VALUES(?,?,?,?,?) ON CONFLICT(task_id,shop_id) DO UPDATE SET result=excluded.result,case_ids=excluded.case_ids,checked_at=excluded.checked_at',(tid,item['shop_id'],item['result'],json.dumps(item['case_ids']),self.ops.clock()))
  self.ops.event(db,task,user['id'],'daily_afternoon_checked',task['status'],{'shops':len(items)})
  return {'message':'下午各店售后复查已保存；未结案件仍需跟进'}
 def remind_afternoon(self,db):
  now=self.ops.clock();day=datetime.fromtimestamp(now,TZ).date().isoformat()
  for row in db.execute('SELECT * FROM daily_work_tasks WHERE day=? AND kind=2',(day,)).fetchall():
   daily=self.get(db,row['task_id']);uid=row['employee_id']
   if now<daily['afternoon_due'] or self.ops.leave.is_off(db,uid,day):continue
   self.ops.notify(db,uid,'下午售后复查','请检查负责店铺，并跟踪未结案件。','dispatch','daily-afternoon:'+row['task_id'],row['task_id'])
 def submit(self,db,user,boss,tid,value):
  self.ops.require(not boss,'员工提交工作结果，由老板验收',403)
  task=self.ops.task(db,tid,user['id'],False);daily=self.get(db,tid)
  self.ops.require(daily is not None and task['status']=='active','仅可提交当前日常任务',409)
  shops=json.loads(task['shop_ids']);kind=daily['kind'];items=value.get('shops',[]);note=value.get('note','')
  self.ops.require(isinstance(note,str) and len(note)<=5000,'说明过长')
  if kind in (1,2,4):
   self.ops.require(isinstance(items,list) and len(items)==len(shops) and all(isinstance(x,dict) for x in items),'请逐店填写结果')
   self.ops.require(len({x.get('shop_id') for x in items})==len(shops) and {x.get('shop_id') for x in items}==set(shops),'请确认所有负责店铺')
   if kind==4:
    supplied=[x.get('image') for x in items if x.get('image') is not None]
    self.ops.require(sum(len(x.get('base64','')) if isinstance(x,dict) and isinstance(x.get('base64'),str) else 3000000 for x in supplied)<=2800000,'截图总大小不能超过2MB')
    for item in items:
     picture=item.pop('image',None)
     if picture is not None:
      result=self.ops.mutate(db,user,False,'POST','/tasks/'+tid+'/discussion',{'text':'上架结果截图','images':[picture]})
      item['image_id']=db.execute('SELECT id FROM discussion_images WHERE discussion_id=?',(result['id'],)).fetchone()[0]
   for item in items:
    if kind in (1,2):self.ops.require(item.get('checked') is True,'请确认每家店已检查')
    if kind==2:
     ids=item.get('case_ids',[]);self.ops.require(isinstance(ids,list) and all(isinstance(x,str) for x in ids) and len(set(ids))==len(ids),'售后案件列表无效')
     for cid in ids:self.ops.require(db.execute('SELECT 1 FROM aftersale_cases WHERE id=? AND shop_id=? AND owner_id=?',(cid,item['shop_id'],user['id'])).fetchone() is not None,'关联的售后案件不属于本店或本人')
     self.ops.require(item.get('result') in ('no_new','found') and (item['result']!='found' or ids),'发现售后时请先建立或关联案件')
    if kind==4:
     if item.get('listed') in ('',None):item['listed']=None
     self.ops.require(item['listed'] is None or type(item['listed']) is int and 0<=item['listed']<=100000,'上架数量应为非负整数或留空')
     self.ops.require(type(item.get('delisted')) is int and 0<=item['delisted']<=100000,'下架数量应为非负整数')
     self.ops.require(isinstance(item.get('reason',''),str) and len(item.get('reason',''))<=500,'异常说明过长')
     if item['delisted']>0:self.ops.require(item.get('low_efficiency_confirmed') is True,'请核实下架商品均已满7天、数据完整且零曝光零点击')
     if not item.get('image_id'):
      self.ops.require(bool(item.get('reason','').strip()),'请提供本店截图，或说明无法提供的原因')
     else:
      image=item.get('image_id');self.ops.require(isinstance(image,str),'有上架时请提供本店截图')
      row=db.execute('SELECT 1 FROM discussion_images i JOIN task_discussions d ON d.id=i.discussion_id WHERE i.id=? AND d.task_id=?',(image,tid)).fetchone();self.ops.require(row is not None,'截图须属于本任务')
  else:self.ops.require(not items,'该任务无需重复填写店铺数据')
  if kind==5:
   remaining=db.execute("SELECT count(*) FROM tasks WHERE employee_id=? AND id!=? AND status IN ('queued','active','paused','interrupted','waiting','awaiting_ack') AND eligible_at<=?",(user['id'],tid,self.ops.clock())).fetchone()[0]
   if remaining:self.ops.require(note.strip(),'有未完成事项，请补充原因和下一步')
  stages=value.get('stage_ids',[])
  self.ops.require(isinstance(stages,list) and all(isinstance(x,str) for x in stages) and len(set(stages))==len(stages),'阶段事项无效')
  for sid in stages:
   stage=db.execute('SELECT * FROM startup_employee_stages WHERE id=?',(sid,)).fetchone();legacy=db.execute('SELECT * FROM legacy_employee_stages WHERE source_task_id=?',(sid,)).fetchone()
   valid=(stage is not None and stage['shop_id'] in shops and stage['kind']==kind and stage['status']=='pending') or (legacy is not None and legacy['employee_id']==user['id'] and legacy['kind']==kind and legacy['status']=='pending' and legacy['eligible_day']<=self.today_string())
   self.ops.require(valid,'阶段事项不属于当前任务或已提交')
  for sid in stages:
   db.execute("UPDATE startup_employee_stages SET status='submitted',submission_task=? WHERE id=?",(tid,sid));db.execute("UPDATE legacy_employee_stages SET status='submitted',submission_task=? WHERE source_task_id=?",(tid,sid))
  evidence=value.get('evidence_ids',[]);self.validate_evidence(db,tid,evidence)
  result={'shops':items,'note':note.strip(),'stage_ids':stages,'evidence_ids':evidence}
  if kind==4:result['total_listed']=sum(x['listed'] for x in items) if all(x['listed'] is not None for x in items) else None;result['total_delisted']=sum(x['delisted'] for x in items)
  db.execute('UPDATE daily_work_tasks SET result=?,submitted=? WHERE task_id=?',(json.dumps(result,ensure_ascii=False),self.ops.clock(),tid))
  self.ops.transition(db,task,'submitted',user['id'],'complete',{'result':result});self.ops.request(db,task,'completion',task['title']+' · 待验收',{'result':result})
  self.ops.promote(db,user['id'],finished=tid)
  return {'id':tid,'status':'submitted','message':'已提交老板验收','result':result}
