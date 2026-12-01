"""Per-employee leave allowance and booking ledger; dates use Asia/Shanghai."""
from datetime import datetime,date,timedelta,time as day_time
import json,uuid
from operations import TZ

class StaffLeave:
 def __init__(self,ops):
  self.ops=ops
  with ops.db() as db:
   db.executescript('''
   CREATE TABLE IF NOT EXISTS leave_grants(employee_id INTEGER NOT NULL,month TEXT NOT NULL,days INTEGER NOT NULL,PRIMARY KEY(employee_id,month));
   CREATE TABLE IF NOT EXISTS leave_bookings(id TEXT PRIMARY KEY,employee_id INTEGER NOT NULL,day TEXT NOT NULL,status TEXT NOT NULL,created REAL NOT NULL,UNIQUE(employee_id,day));
   CREATE TABLE IF NOT EXISTS leave_events(id INTEGER PRIMARY KEY,employee_id INTEGER NOT NULL,actor_id INTEGER NOT NULL,action TEXT NOT NULL,day TEXT,detail TEXT NOT NULL,created REAL NOT NULL);
   CREATE TABLE IF NOT EXISTS leave_coverages(day TEXT NOT NULL,shop_id TEXT NOT NULL,original_employee_id INTEGER NOT NULL,cover_employee_id INTEGER NOT NULL,PRIMARY KEY(day,shop_id));
   CREATE TABLE IF NOT EXISTS notification_handoffs(notification_id TEXT PRIMARY KEY,from_employee_id INTEGER NOT NULL,to_employee_id INTEGER NOT NULL,created REAL NOT NULL);
   CREATE TABLE IF NOT EXISTS notification_retractions(notification_id TEXT PRIMARY KEY,reason TEXT NOT NULL,created REAL NOT NULL);
   ''')
 def today(self):return datetime.fromtimestamp(self.ops.clock(),TZ).date()
 def employee(self,uid):self.ops.require(type(uid) is int and uid in [e['id'] for e in self.ops.base.config['employees']],'请选择已配置员工')
 def event(self,db,uid,actor,action,day=None,detail=None):db.execute('INSERT INTO leave_events(employee_id,actor_id,action,day,detail,created) VALUES(?,?,?,?,?,?)',(uid,actor,action,day,json.dumps(detail or {},ensure_ascii=False),self.ops.clock()))
 def balance(self,db,uid):
  self.employee(uid);today=self.today();month=today.strftime('%Y-%m');first=month+'-01'
  prior=db.execute('SELECT COALESCE(SUM(days),0) FROM leave_grants WHERE employee_id=? AND month<?',(uid,month)).fetchone()[0]
  earlier=db.execute("SELECT count(*) FROM leave_bookings WHERE employee_id=? AND day<? AND status IN ('booked','taken')",(uid,first)).fetchone()[0]
  added=db.execute('SELECT COALESCE(SUM(days),0) FROM leave_grants WHERE employee_id=? AND month=?',(uid,month)).fetchone()[0]
  taken=db.execute("SELECT count(*) FROM leave_bookings WHERE employee_id=? AND status='taken' AND day>=?",(uid,first)).fetchone()[0]
  reserved=db.execute("SELECT count(*) FROM leave_bookings WHERE employee_id=? AND status='booked'",(uid,)).fetchone()[0]
  carry=prior-earlier;return {'carry':carry,'added':added,'taken':taken,'reserved':reserved,'available':carry+added-taken-reserved,'month':month}
 def date(self,value):
  try:self.ops.require(isinstance(value,str) and len(value)==10 and date.fromisoformat(value).isoformat()==value,'日期格式无效');return date.fromisoformat(value)
  except ValueError:raise self.ops.Error('日期格式无效',400)
 def is_off(self,db,uid,day):return db.execute("SELECT 1 FROM leave_bookings WHERE employee_id=? AND day=? AND status IN ('booked','taken')",(uid,day)).fetchone() is not None
 def next_work(self,db,uid,now,settings):
  from operations import next_work
  candidate=now
  for _ in range(370):
   candidate=next_work(candidate,settings);day=datetime.fromtimestamp(candidate,TZ).date()
   if not self.is_off(db,uid,day.isoformat()):return candidate
   candidate=datetime.combine(day+timedelta(days=1),day_time(),TZ).timestamp()
  raise self.ops.Error('未来工作时间无法确定',409)
 def working_seconds(self,db,uid,start,end,settings):
  from operations import work_seconds
  if not start or end<=start:return 0
  current=datetime.fromtimestamp(start,TZ).date();last=datetime.fromtimestamp(end,TZ).date();total=0
  while current<=last:
   a=datetime.combine(current,day_time(),TZ).timestamp();b=datetime.combine(current+timedelta(days=1),day_time(),TZ).timestamp()
   if not self.is_off(db,uid,current.isoformat()):total+=work_seconds(max(a,start),min(b,end),settings)
   current+=timedelta(days=1)
  return total
 def recompute_cover(self,db,day):
  employees=[e['id'] for e in self.ops.base.config['employees'] if not self.is_off(db,e['id'],day)]
  shops=db.execute('SELECT shop_id,employee_id FROM shop_profiles WHERE enabled=1 AND start_date<=? ORDER BY shop_id',(day,)).fetchall()
  existing={r['shop_id']:dict(r) for r in db.execute('SELECT * FROM leave_coverages WHERE day=?',(day,))}
  workloads={uid:sum(1 for s in shops if s['employee_id']==uid) for uid in employees};desired={}
  for shop in shops:
   if not self.is_off(db,shop['employee_id'],day):continue
   if not employees:continue
   old=existing.get(shop['shop_id']);cover=old['cover_employee_id'] if old and old['cover_employee_id'] in employees else min(employees,key=lambda uid:(workloads[uid],uid))
   desired[shop['shop_id']]={'original_employee_id':shop['employee_id'],'cover_employee_id':cover};workloads[cover]+=1
  changed=any(sid not in existing or existing[sid]['cover_employee_id']!=v['cover_employee_id'] or existing[sid]['original_employee_id']!=v['original_employee_id'] for sid,v in desired.items()) or set(existing)!=set(desired)
  if changed:
   db.execute('DELETE FROM leave_coverages WHERE day=?',(day,))
   for sid,v in desired.items():db.execute('INSERT INTO leave_coverages VALUES(?,?,?,?)',(day,sid,v['original_employee_id'],v['cover_employee_id']))
   for sid,v in desired.items():
    if sid not in existing or existing[sid]['cover_employee_id']!=v['cover_employee_id']:
     self.event(db,v['original_employee_id'],0,'coverage_assigned',day,{'shop_id':sid,'cover_employee_id':v['cover_employee_id']})
     self.ops.notify(db,v['cover_employee_id'],'已安排临时代班','请到工作台查看负责店铺和当日任务。','dispatch',f'leave-cover:{day}:{v["cover_employee_id"]}')
  if changed and day==self.today().isoformat() and hasattr(self.ops,'daily') and self.ops.daily.enabled(db):
   for source in db.execute("SELECT DISTINCT t.* FROM tasks t JOIN daily_coverage_links l ON l.source_task_id=t.id WHERE t.status='handoff'").fetchall():
    links=db.execute('SELECT l.*,t.status AS cover_status FROM daily_coverage_links l JOIN tasks t ON t.id=l.cover_task_id WHERE l.source_task_id=?',(source['id'],)).fetchall()
    invalid=any(x['shop_id'] not in desired or desired[x['shop_id']]['cover_employee_id']!=db.execute('SELECT employee_id FROM tasks WHERE id=?',(x['cover_task_id'],)).fetchone()[0] for x in links)
    if not invalid:continue
    if all(x['cover_status'] in ('queued','active','paused','interrupted') for x in links):
     db.execute('DELETE FROM daily_coverage_links WHERE source_task_id=?',(source['id'],))
     task=dict(source);task['interrupted_by']=None;task['pause_reason']='代班安排已变化，原进度保留';self.ops.transition(db,task,'queued',0,'daily_handoff_reverted')
    else:
     for boss in self.ops.base.config['supervisor_ids']:self.ops.notify(db,boss,'代班安排变化，已有工作需核对','相关工作已提交，请核实原记录后安排。','request',f'leave-handoff-review:{source["id"]}:{boss}',urgent=True)
   # Existing daily snapshots must not silently gain or lose stores after work was submitted.
   changed={*existing,*desired}
   for row in db.execute("SELECT d.*,t.status,t.shop_ids FROM daily_work_tasks d JOIN tasks t ON t.id=d.task_id WHERE d.day=?",(day,)).fetchall():
    current=set(json.loads(row['shop_ids']));effective={s['shop_id'] for s in shops if (not self.is_off(db,s['employee_id'],day) and s['employee_id']==row['employee_id']) or (s['shop_id'] in desired and desired[s['shop_id']]['cover_employee_id']==row['employee_id'])}
    if not (current & changed or effective & changed) or current==effective:continue
    if row['status'] in ('queued','active','paused','interrupted') and effective:
     db.execute('UPDATE tasks SET shop_ids=? WHERE id=?',(json.dumps(sorted(effective)),row['task_id']))
    elif row['status'] in ('queued','active','paused','interrupted') and not effective and not self.is_off(db,row['employee_id'],day):
     task=dict(db.execute('SELECT * FROM tasks WHERE id=?',(row['task_id'],)).fetchone());task['pause_reason']='代班已撤销，保留历史和进度';self.ops.transition(db,task,'withdrawn',0,'daily_coverage_withdrawn')
    elif row['status'] in ('submitted','completed') and current!=effective:
     for boss in self.ops.base.config['supervisor_ids']:self.ops.notify(db,boss,'临时代班需核对已提交工作','店铺变动发生在员工提交之后，请安排补查并保留原记录。','request',f'leave-late:{row["task_id"]}:{boss}',urgent=True)
  for original in {s['employee_id'] for s in shops if self.is_off(db,s['employee_id'],day) and s['shop_id'] not in desired}:
   self.coverage_notice(db,original,day)
  return desired
 def covers(self,db,uid,sid,day):return db.execute('SELECT 1 FROM leave_coverages WHERE day=? AND shop_id=? AND cover_employee_id=?',(day,sid,uid)).fetchone() is not None
 def handoff_cases(self,db,day):
  employees=[e['id'] for e in self.ops.base.config['employees'] if not self.is_off(db,e['id'],day)]
  for case in db.execute("SELECT * FROM aftersale_cases WHERE status!='closed'").fetchall():
   previous=case['owner_id']
   if not self.is_off(db,previous,day):continue
   task=db.execute('SELECT * FROM tasks WHERE id=?',(case['task_id'],)).fetchone()
   if not task or task['status'] not in ('queued','active','paused','interrupted','waiting','awaiting_ack','submitted'):continue
   profile=db.execute('SELECT employee_id FROM shop_profiles WHERE shop_id=? AND enabled=1',(case['shop_id'],)).fetchone()
   assigned=db.execute('SELECT cover_employee_id FROM leave_coverages WHERE day=? AND shop_id=?',(day,case['shop_id'])).fetchone()
   candidate=assigned['cover_employee_id'] if assigned and assigned['cover_employee_id'] in employees else profile['employee_id'] if profile and profile['employee_id'] in employees else (employees[0] if employees else None)
   if candidate is None or candidate==previous:continue
   t=dict(task)
   if t['status'] in ('active','interrupted'):
    t['interrupted_by']=None;self.ops.transition(db,t,'queued',0,'aftersale_coverage_handoff',{'previous_employee_id':previous,'next_employee_id':candidate})
   db.execute('UPDATE tasks SET employee_id=? WHERE id=?',(candidate,t['id']))
   db.execute('UPDATE aftersale_cases SET owner_id=?,version=version+1 WHERE id=?',(candidate,case['id']))
   db.execute("INSERT OR IGNORE INTO notification_handoffs(notification_id,from_employee_id,to_employee_id,created) SELECT id,?,?,? FROM notifications WHERE task_id=? AND user_id=? AND confirmed_at IS NULL",(previous,candidate,self.ops.clock(),t['id'],previous))
   self.ops.engine_job(db,t['id'],'assign')
   self.ops.business.event(db,0,'case_coverage_handoff',task=t['id'],case=case['id'],shop=case['shop_id'],detail={'previous_employee_id':previous,'next_employee_id':candidate})
   db.execute("UPDATE notification_delivery SET status='cancelled',last_error='售后案件已交接' WHERE status IN ('pending','retry','blocked') AND notification_id IN (SELECT id FROM notifications WHERE task_id=? AND user_id=?)",(t['id'],previous))
   if t['status']=='awaiting_ack':
    reply=db.execute("SELECT * FROM notifications WHERE task_id=? AND user_id=? AND kind='reply' AND request_id IS NOT NULL ORDER BY created DESC LIMIT 1",(t['id'],previous)).fetchone()
    if reply:
     self.ops.notify(db,candidate,reply['title'],reply['body'],'reply',f'leave-case-reply:{reply["id"]}:{candidate}',t['id'],reply['request_id'],urgent=bool(reply['urgent']))
    else:
     for boss in self.ops.base.config['supervisor_ids']:self.ops.notify(db,boss,'售后交接需要核对回复','待确认回复的原通知未找到，请人工核对并通知代班人员。','request',f'leave-case-reply-missing:{case["id"]}:{boss}',urgent=True)
   self.ops.notify(db,candidate,'已接手售后案件','请及时查看截止时间及下一步，实际结果仍需核实。','dispatch',f'leave-case:{case["id"]}:{candidate}',t['id'],urgent=True)
   self.ops.promote(db,candidate)
 def handoff_issues(self,db,day):
  on_duty=[e['id'] for e in self.ops.base.config['employees'] if not self.is_off(db,e['id'],day)]
  for row in db.execute("SELECT t.* FROM task_issue_links l JOIN tasks t ON t.id=l.task_id WHERE t.status IN ('queued','active','paused','interrupted','waiting','awaiting_ack','submitted')").fetchall():
   previous=row['employee_id']
   if not self.is_off(db,previous,day):continue
   shops=json.loads(row['shop_ids']);candidates=[]
   for uid in on_duty:
    if all((profile:=db.execute('SELECT employee_id FROM shop_profiles WHERE shop_id=? AND enabled=1',(sid,)).fetchone()) is not None and (profile['employee_id']==uid or self.covers(db,uid,sid,day)) for sid in shops):candidates.append(uid)
   if not candidates:
    for boss in self.ops.base.config['supervisor_ids']:self.ops.notify(db,boss,'平台异常需要安排接手','原负责人休息且未找到能覆盖全部相关店铺的人员，请核对平台时限。','request',f'leave-issue-uncovered:{row["id"]}:{day}:{boss}',row['id'],urgent=True)
    continue
   candidate=candidates[0];task=dict(row)
   if task['status'] in ('active','interrupted'):
    task['interrupted_by']=None;self.ops.transition(db,task,'queued',0,'issue_coverage_handoff',{'previous_employee_id':previous,'next_employee_id':candidate})
   db.execute('UPDATE tasks SET employee_id=? WHERE id=?',(candidate,task['id']))
   db.execute("INSERT OR IGNORE INTO notification_handoffs(notification_id,from_employee_id,to_employee_id,created) SELECT id,?,?,? FROM notifications WHERE task_id=? AND user_id=? AND confirmed_at IS NULL",(previous,candidate,self.ops.clock(),task['id'],previous))
   db.execute("UPDATE notification_delivery SET status='cancelled',last_error='平台异常已交接' WHERE status IN ('pending','retry','blocked') AND notification_id IN (SELECT id FROM notifications WHERE task_id=? AND user_id=?)",(task['id'],previous))
   self.ops.engine_job(db,task['id'],'assign');self.ops.event(db,task,0,'issue_coverage_handoff',task['status'],{'previous_employee_id':previous,'next_employee_id':candidate})
   if task['status']=='awaiting_ack':
    reply=db.execute("SELECT * FROM notifications WHERE task_id=? AND user_id=? AND kind='reply' AND request_id IS NOT NULL ORDER BY created DESC LIMIT 1",(task['id'],previous)).fetchone()
    if reply:self.ops.notify(db,candidate,reply['title'],reply['body'],'reply',f'leave-issue-reply:{reply["id"]}:{candidate}',task['id'],reply['request_id'],urgent=bool(reply['urgent']))
    else:
     for boss in self.ops.base.config['supervisor_ids']:self.ops.notify(db,boss,'平台异常交接需要核对回复','原回复通知未找到，请人工核对并通知代班人员。','request',f'leave-issue-reply-missing:{task["id"]}:{boss}',task['id'],urgent=True)
   self.ops.notify(db,candidate,'已接手平台异常','请查看店铺、已核实时限及待处理记录。','dispatch',f'leave-issue:{task["id"]}:{candidate}',task['id'],urgent=True)
   self.ops.promote(db,candidate)
 def coverage_notice(self,db,uid,day):
  shops=db.execute('SELECT count(*) FROM shop_profiles WHERE enabled=1 AND employee_id=?',(uid,)).fetchone()[0]
  open_cases=db.execute("SELECT count(*) FROM aftersale_cases WHERE owner_id=? AND status!='closed'",(uid,)).fetchone()[0]
  if not shops and not open_cases:return
  others=[e['id'] for e in self.ops.base.config['employees'] if e['id']!=uid and not self.is_off(db,e['id'],day)]
  if not others or open_cases:
   booking=db.execute("SELECT id FROM leave_events WHERE employee_id=? AND day=? AND action='book' ORDER BY id DESC LIMIT 1",(uid,day)).fetchone()
   sequence=booking['id'] if booking else 0
   employee=next((e for e in self.ops.base.config['employees'] if e['id']==uid),{});name=employee.get('name') or employee.get('username') or '员工'
   for boss in self.ops.base.config['supervisor_ids']:
    self.ops.notify(db,boss,'员工休息，店铺需要值班安排',f'{name} 于 {day} 休息，请安排订单、客服和售后接手；未安排不代表已经处理。','request',f'leave-coverage:{uid}:{day}:{boss}:{sequence}',urgent=True)
 def grant(self,db,user,boss,value):
  self.ops.require(boss,'只有老板可设置休息额度',403);uid=value.get('employee_id');self.employee(uid);month=value.get('month','');days=value.get('days')
  self.ops.require(isinstance(month,str) and len(month)==7,'月份格式无效')
  self.date(month+'-01');self.ops.require(month>=self.today().strftime('%Y-%m'),'历史月份不可直接改动')
  self.ops.require(type(days) is int and 0<=days<=31,'每月额度须为0至31天')
  previous=db.execute('SELECT days FROM leave_grants WHERE employee_id=? AND month=?',(uid,month)).fetchone();before=previous[0] if previous else 0
  db.execute('INSERT INTO leave_grants VALUES(?,?,?) ON CONFLICT(employee_id,month) DO UPDATE SET days=excluded.days',(uid,month,days))
  self.ops.require(self.balance(db,uid)['available']>=0,'已使用或预约的额度不能被扣除',409)
  self.event(db,uid,user['id'],'grant',month+'-01',{'before':before,'after':days});return {'message':'额度已更新','balance':self.balance(db,uid)}
 def book(self,db,user,boss,value):
  self.ops.require(not boss,'员工自行选择休息日',403);uid=user['id'];self.employee(uid);day=self.date(value.get('day'))
  self.ops.require(day>=self.today(),'不能预约过去日期');self.ops.require(self.balance(db,uid)['available']>=1,'可安排的休息额度不足',409)
  current=db.execute('SELECT * FROM leave_bookings WHERE employee_id=? AND day=?',(uid,day.isoformat())).fetchone()
  self.ops.require(current is None or current['status']=='cancelled','该日期已预约或已休',409)
  state='taken' if day==self.today() else 'booked';ident=current['id'] if current else str(uuid.uuid4());now=self.ops.clock()
  db.execute('INSERT INTO leave_bookings VALUES(?,?,?,?,?) ON CONFLICT(employee_id,day) DO UPDATE SET status=excluded.status,created=excluded.created',(ident,uid,day.isoformat(),state,now))
  self.event(db,uid,uid,'book',day.isoformat(),{'status':state})
  if day==self.today():
   active=db.execute("SELECT * FROM tasks WHERE employee_id=? AND status='active'",(uid,)).fetchone()
   if active:
    task=dict(active);task['interrupted_by']='leave:'+day.isoformat();self.ops.transition(db,task,'interrupted',uid,'interrupt',{'reason':'员工登记当天休息，进度保留'})
  self.recompute_cover(db,day.isoformat())
  if day==self.today():self.handoff_cases(db,day.isoformat());self.handoff_issues(db,day.isoformat())
  self.coverage_notice(db,uid,day.isoformat())
  return {'message':'休息日已登记','id':ident,'balance':self.balance(db,uid)}
 def cancel(self,db,user,boss,value):
  self.ops.require(not boss,'员工取消本人未休预约',403);uid=user['id'];day=self.date(value.get('day'))
  row=db.execute('SELECT * FROM leave_bookings WHERE employee_id=? AND day=?',(uid,day.isoformat())).fetchone()
  self.ops.require(row is not None and row['status']=='booked' and day>self.today(),'已发生或当天休息不能自行撤销',409)
  db.execute("UPDATE leave_bookings SET status='cancelled' WHERE id=?",(row['id'],));self.event(db,uid,uid,'cancel',day.isoformat())
  now=self.ops.clock();settings=self.ops.settings(db)
  coverage=db.execute("SELECT n.id,n.user_id,n.confirmed_at,d.status FROM notifications n LEFT JOIN notification_delivery d ON d.notification_id=n.id WHERE n.dedupe LIKE ?",(f'leave-coverage:{uid}:{day.isoformat()}:%',)).fetchall()
  cancel_event=db.execute("SELECT id FROM leave_events WHERE employee_id=? AND day=? AND action='cancel' ORDER BY id DESC LIMIT 1",(uid,day.isoformat())).fetchone()['id']
  for n in coverage:
   added=db.execute('INSERT OR IGNORE INTO notification_retractions VALUES(?,?,?)',(n['id'],'休息预约已取消',now)).rowcount
   if not added:continue
   db.execute("UPDATE notification_delivery SET status='cancelled',last_error='休息预约已取消' WHERE notification_id=? AND status IN ('pending','retry','blocked')",(n['id'],))
   if n['confirmed_at'] is not None or n['status'] in ('accepted','sending','uncertain'):
    employee=next((e for e in self.ops.base.config['employees'] if e['id']==uid),{});name=employee.get('name') or employee.get('username') or '员工'
    self.ops.notify(db,n['user_id'],'员工休息预约已取消',f'{name} 的 {day.isoformat()} 休息预约已取消，请按最新排班安排。','request',f'leave-cancel:{uid}:{day.isoformat()}:{cancel_event}:{n["user_id"]}',urgent=True)
  for notice in db.execute('SELECT id,due_at,urgent FROM notifications WHERE user_id=? AND confirmed_at IS NULL AND due_at>?',(uid,now)).fetchall():
   new_due=self.next_work(db,uid,now,settings)
   if new_due>=notice['due_at']:continue
   db.execute('UPDATE notifications SET due_at=? WHERE id=?',(new_due,notice['id']))
   db.execute("UPDATE notification_delivery SET next_attempt=? WHERE notification_id=? AND status='pending' AND last_error IN ('','等待下一工作时段') AND next_attempt>=?",(new_due,notice['id'],notice['due_at']))
  self.recompute_cover(db,day.isoformat())
  if day==self.today():self.ops.promote(db,uid)
  return {'message':'预约已取消','balance':self.balance(db,uid)}
 def tick(self,db):
  day=self.today().isoformat()
  for active in db.execute("SELECT * FROM tasks WHERE status='active'").fetchall():
   for booking in db.execute("SELECT * FROM leave_bookings WHERE employee_id=? AND status IN ('booked','taken') AND day<=? ORDER BY day",(active['employee_id'],day)).fetchall():
    midnight=datetime.combine(self.date(booking['day']),datetime.min.time(),tzinfo=TZ).timestamp()
    if active['active_since'] is not None and active['active_since'] < midnight+86400:
     task=dict(active);task['interrupted_by']='leave:'+booking['day']
     self.ops.transition(db,task,'interrupted',0,'interrupt',{'reason':'预约的休息日开始，进度保留'},stop_at=midnight)
     break
  self.recompute_cover(db,day)
  self.handoff_cases(db,day)
  self.handoff_issues(db,day)
  for booking in db.execute("SELECT * FROM leave_bookings WHERE status IN ('booked','taken') AND day=?",(day,)).fetchall():self.coverage_notice(db,booking['employee_id'],day)
  for row in db.execute("SELECT * FROM leave_bookings WHERE status='booked' AND day<=?",(day,)).fetchall():
   db.execute("UPDATE leave_bookings SET status='taken' WHERE id=?",(row['id'],));self.event(db,row['employee_id'],0,'taken',row['day'])
 def route_get(self,db,user,boss,path):
  self.ops.require(path=='/leave','排班接口不存在',404)
  users=self.ops.base.config['employees'] if boss else [user];out=[]
  for u in users:
   uid=u['id'];self.employee(uid);bookings=[dict(r) for r in db.execute('SELECT id,day,status FROM leave_bookings WHERE employee_id=? ORDER BY day DESC',(uid,))]
   events=[dict(r) for r in db.execute('SELECT actor_id,action,day,detail,created FROM leave_events WHERE employee_id=? ORDER BY id DESC LIMIT 100',(uid,))]
   out.append({'employee_id':uid,'name':u.get('name',u.get('username','员工')),'balance':self.balance(db,uid),'bookings':bookings,'events':events})
  return {'employees':out}
