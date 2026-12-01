"""Auditable reviews; unknown deadlines are not treated as on-time."""
import json


class Quality:
 def __init__(self,ops):
  self.ops=ops
  with ops.db() as db:
   db.executescript('''
   CREATE TABLE IF NOT EXISTS quality_reviews(task_id TEXT PRIMARY KEY,decision TEXT NOT NULL,reason TEXT NOT NULL,evidence TEXT NOT NULL,actor INTEGER NOT NULL,updated REAL NOT NULL);
   CREATE TABLE IF NOT EXISTS quality_review_events(id INTEGER PRIMARY KEY,task_id TEXT NOT NULL,actor INTEGER NOT NULL,decision TEXT NOT NULL,reason TEXT NOT NULL,evidence TEXT NOT NULL,created REAL NOT NULL);
   ''')

 def review(self,db,user,boss,value):
  self.ops.require(boss,'只有老板可以确认返工原因',403)
  tid=value.get('task_id');task=self.ops.task(db,tid,user['id'],True);self.ops.require(task['status']=='completed','仅已验收任务可以复核',409)
  decision=value.get('decision');reason=value.get('reason','');evidence=value.get('evidence','')
  self.ops.require(decision in ('no_rework','employee_error','external_change','boss_change') and isinstance(reason,str) and 0<len(reason.strip())<=1000 and isinstance(evidence,str) and len(evidence)<=1000,'请选择复核结果并填写原因')
  now=self.ops.clock();args=(tid,decision,reason.strip(),evidence.strip(),user['id'],now)
  db.execute('INSERT INTO quality_reviews VALUES(?,?,?,?,?,?) ON CONFLICT(task_id) DO UPDATE SET decision=excluded.decision,reason=excluded.reason,evidence=excluded.evidence,actor=excluded.actor,updated=excluded.updated',args)
  db.execute('INSERT INTO quality_review_events(task_id,decision,reason,evidence,actor,created) VALUES(?,?,?,?,?,?)',args)
  return {'message':'已保存老板复核结果'}

 def report(self,db,user,boss,days,employee=None,shop=None):
  self.ops.require(boss,'只有老板可以查看质量统计',403);self.ops.require(days in (1,7,14,30),'统计时间无效')
  start=self.ops.clock()-days*86400;params=[start,self.ops.clock()]
  rows=db.execute("SELECT t.id,t.employee_id,t.shop_ids,max(e.created) AS approved_at FROM tasks t JOIN events e ON e.task_id=t.id AND e.action='approve' WHERE t.status='completed' AND e.created>=? AND e.created<=? GROUP BY t.id",params).fetchall()
  groups={};details=[]
  def group(uid):return groups.setdefault(uid,{'employee_id':uid,'completed':0,'reviewed':0,'employee_error':0,'excluded_other':0,'due_sample':0,'due_on_time':0,'due_excluded':0,'platform_sample':0,'platform_on_time':0,'issues':0,'issues_done':0,'issues_pending':0,'issues_waiting':0,'issues_overdue':0})
  for row in rows:
   if employee is not None and row['employee_id']!=employee:continue
   if shop and shop not in json.loads(row['shop_ids']):continue
   key=row['employee_id'];g=group(key);g['completed']+=1
   review=db.execute('SELECT * FROM quality_reviews WHERE task_id=?',(row['id'],)).fetchone()
   if review:
    g['reviewed']+=1;g['employee_error']+=int(review['decision']=='employee_error');g['excluded_other']+=int(review['decision'] in ('external_change','boss_change'))
    detail=dict(review);detail['employee_id']=key;details.append(detail)
  for row in db.execute("SELECT r.employee_id,r.status AS request_status,t.status AS task_status,t.shop_ids,COALESCE((SELECT deadline_at FROM issue_deadlines i WHERE i.task_id=t.id),(SELECT deadline_at FROM aftersale_cases c WHERE c.task_id=t.id)) AS deadline FROM requests r JOIN tasks t ON t.id=r.task_id WHERE r.kind IN ('help','approval','aftersale') AND r.created BETWEEN ? AND ? AND t.status NOT IN ('archived','cancelled')",(start,self.ops.clock())):
   if employee is not None and row['employee_id']!=employee:continue
   if shop and shop not in json.loads(row['shop_ids']):continue
   g=group(row['employee_id']);g['issues']+=1
   if row['task_status']=='completed':g['issues_done']+=1
   else:
    g['issues_waiting']+=1;g['issues_pending']+=int(row['request_status']=='pending')
    g['issues_overdue']+=int(row['deadline'] is not None and row['deadline']<self.ops.clock())
  from datetime import datetime
  from operations import TZ
  settings=self.ops.settings(db)
  candidates=db.execute('''SELECT t.*,COALESCE((SELECT deadline_at FROM issue_deadlines i WHERE i.task_id=t.id),
      (SELECT deadline_at FROM aftersale_cases c WHERE c.task_id=t.id),
      (SELECT deadline_at FROM employee_applications a WHERE a.task_id=t.id),
      (SELECT deadline_at FROM manual_task_deadlines m WHERE m.task_id=t.id)) AS deadline,
      EXISTS(SELECT 1 FROM issue_deadlines i WHERE i.task_id=t.id) OR EXISTS(SELECT 1 FROM aftersale_cases c WHERE c.task_id=t.id) AS platform
      FROM tasks t WHERE t.status NOT IN ('archived','cancelled') ''').fetchall()
  for t in candidates:
   due=t['deadline']
   if due is None or not start<=due<=self.ops.clock():continue
   if employee is not None and t['employee_id']!=employee:continue
   shop_ids=json.loads(t['shop_ids'])
   if shop and shop not in shop_ids:continue
   g=group(t['employee_id']);d=datetime.fromtimestamp(due,TZ)
   events=db.execute("SELECT action,created FROM events WHERE task_id=? AND created<=? ORDER BY created",(t['id'],due)).fetchall()
   uncertain=any(e['action'] in ('pause','problem','interrupt','shop_reassignment','shop_handoff','dispatch_handoff','dispatch_reassigned','aftersale_coverage_handoff','issue_coverage_handoff') for e in events)
   start_day=datetime.fromtimestamp(t['created'],TZ).date().isoformat();end_day=d.date().isoformat()
   off=db.execute("SELECT 1 FROM leave_bookings WHERE employee_id=? AND status IN ('booked','taken') AND day BETWEEN ? AND ? LIMIT 1",(t['employee_id'],start_day,end_day)).fetchone()
   reassigned=any(db.execute('SELECT 1 FROM shop_assignment_history WHERE shop_id=? AND changed BETWEEN ? AND ? LIMIT 1',(sid,t['created'],due)).fetchone() for sid in shop_ids)
   schedule_changed=db.execute("SELECT 1 FROM events WHERE action='settings' AND created BETWEEN ? AND ? LIMIT 1",(t['created'],due)).fetchone()
   submissions=db.execute("SELECT count(*) FROM events WHERE task_id=? AND action='complete'",(t['id'],)).fetchone()[0]
   if uncertain or off or reassigned or schedule_changed or submissions>1 or t['created']>due or d.weekday() not in settings['workdays'] or not settings['start_hour']<=d.hour<settings['end_hour']:
    g['due_excluded']+=1;continue
   completed=db.execute("SELECT max(created) FROM events WHERE task_id=? AND action='complete'",(t['id'],)).fetchone()[0]
   on_time=completed is not None and completed<=due;g['due_sample']+=1;g['due_on_time']+=int(on_time)
   if t['platform']:g['platform_sample']+=1;g['platform_on_time']+=int(on_time)
  for g in groups.values():
   g['rework_rate']=g['employee_error']/g['reviewed'] if g['reviewed'] else None;g['unreviewed']=g['completed']-g['reviewed']
   g['on_time_rate']=g['due_on_time']/g['due_sample'] if g['due_sample'] else None;g['platform_rate']=g['platform_on_time']/g['platform_sample'] if g['platform_sample'] else None
  return {'employees':list(groups.values()),'reviews':details,'note':'完成及时率只按工作台中已记录、已到期的截止时间计算；休假、等待/暂缓、转交、工作时间变更及截止在非工作时段的事项排除并显示数量。平台处理仅代表工作台记录，不代表外部平台真实状态。返工比例仅以老板已复核事项为样本。异常以工作台求助/审批事件及当前负责人为准，多次上报分别计数。'}
