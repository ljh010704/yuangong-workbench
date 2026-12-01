"""Import the agreed ABC plan while retaining an auditable, recoverable old queue."""
import csv, hashlib, json, re, uuid
from datetime import datetime, timedelta, time
from pathlib import Path
from operations import TZ

class TaskPlan:
    def __init__(self, ops):
        self.ops = ops
        with ops.db() as db:
            db.executescript('''
            CREATE TABLE IF NOT EXISTS task_plan_batches(id TEXT PRIMARY KEY, source_sha256 TEXT NOT NULL, start_date TEXT NOT NULL, created REAL NOT NULL, active INTEGER NOT NULL);
            CREATE TABLE IF NOT EXISTS task_plan_items(task_id TEXT PRIMARY KEY, batch_id TEXT NOT NULL, source_id TEXT NOT NULL, day INTEGER NOT NULL, priority INTEGER NOT NULL, labels TEXT NOT NULL, project TEXT NOT NULL, trigger INTEGER NOT NULL, activated INTEGER NOT NULL DEFAULT 0, UNIQUE(batch_id,source_id));
            CREATE TABLE IF NOT EXISTS task_plan_archive(task_id TEXT PRIMARY KEY, batch_id TEXT NOT NULL, original_status TEXT NOT NULL, archived REAL NOT NULL);
            ''')
    def parse(self, path):
        raw=Path(path).read_bytes()
        rows=list(csv.DictReader(raw.decode('utf-8-sig').splitlines()))
        self.ops.require(len(rows)==171,'任务表应包含171条任务')
        seen=set();out=[]
        for i,r in enumerate(rows):
            self.ops.require(set(r)=={'Title','Description','Priority','Labels','Project'},'任务表列名不匹配')
            match=re.search(r'任务编号：(ABC-\d{2}-\d{3}) ｜ 负责人：(员工|店主) ｜ Day：D(\d{2})',r['Description'])
            self.ops.require(match is not None and match[1] not in seen and 1<=int(match[3])<=14,'任务编号、负责人或日期不正确')
            self.ops.require(r['Priority'] in ('1','2','3','4','5') and r['Title'].strip() and r['Description'].strip(),'任务内容或优先级不正确')
            shop=r['Project'].split('｜')[-1];self.ops.require(shop in ('A店','B店','C店','统筹'),'任务店铺不正确')
            seen.add(match[1]);out.append(dict(r,source_id=match[1],role=match[2],day=int(match[3]),shop=shop,trigger='触发任务' in r['Labels'].split(','),ordinal=i))
        return hashlib.sha256(raw).hexdigest(),out
    def replace(self, db, path, start, actor=0):
        digest,rows=self.parse(path);start_date=datetime.fromisoformat(start).date();now=self.ops.clock()
        self.ops.require(not db.execute("SELECT 1 FROM aftersale_cases WHERE status!='closed'").fetchone(),'存在未结售后案件，不能自动替换现有任务')
        bid=str(uuid.uuid4());shops={r['alias']:r['id'] for r in db.execute('SELECT id,alias FROM shops')}
        self.ops.require(set(shops)>={'A','B','C'},'缺少A、B、C店')
        employees=self.ops.base.config['employees'];self.ops.require(len(employees)>0,'未配置员工')
        boss=self.ops.base.config['supervisor_ids'][0]
        db.execute('UPDATE task_plan_batches SET active=0 WHERE active=1')
        db.execute('INSERT INTO task_plan_batches VALUES(?,?,?,?,1)',(bid,digest,start,now))
        old=[dict(r) for r in db.execute("SELECT * FROM tasks WHERE status!='archived'")]
        for task in old:
            db.execute('INSERT OR REPLACE INTO task_plan_archive VALUES(?,?,?,?)',(task['id'],bid,task['status'],now))
            self.ops.transition(db,task,'archived',actor,'archive_for_plan',{'source':'用户请求替换旧任务','batch':bid})
        db.execute("UPDATE engine_outbox SET status='done',last_error='旧任务已归档，停止同步' WHERE status!='done' AND task_id IN (SELECT task_id FROM task_plan_archive WHERE batch_id=?)",(bid,))
        db.execute("UPDATE notification_delivery SET status='cancelled',last_error='旧任务已归档' WHERE status IN ('pending','retry','blocked') AND notification_id IN (SELECT id FROM notifications WHERE task_id IN (SELECT task_id FROM task_plan_archive WHERE batch_id=?))",(bid,))
        db.execute("UPDATE notifications SET confirmed_at=COALESCE(confirmed_at,?),reminder_sent_at=COALESCE(reminder_sent_at,?) WHERE task_id IN (SELECT task_id FROM task_plan_archive WHERE batch_id=?)",(now,now,bid))
        db.execute("UPDATE business_tasks SET business_key='archived:'||task_id||':'||business_key WHERE task_id IN (SELECT task_id FROM task_plan_archive WHERE batch_id=?)",(bid,))
        # Retain historical checks but free their slot for a newly generated check.
        for c in db.execute("SELECT c.id FROM aftersale_checks c JOIN task_plan_archive a ON a.task_id=c.task_id WHERE a.batch_id=?",(bid,)).fetchall():
            db.execute("UPDATE aftersale_checks SET slot=slot||'-archived-'||id WHERE id=?",(c['id'],))
        for r in rows:
            tid=str(uuid.uuid4());day=start_date+timedelta(days=r['day']-1)
            eligible=datetime.combine(day,time(self.ops.settings(db)['start_hour']),TZ).timestamp()
            shop_ids=[shops[r['shop'][0]]] if r['shop']!='统筹' else [shops[x] for x in 'ABC']
            owner=boss if r['role']=='店主' else employees[0]['id']
            status='paused' if r['trigger'] else 'queued';reason='事件发生后再手动处理' if r['trigger'] else ''
            db.execute('INSERT INTO tasks(id,title,instructions,employee_id,shop_ids,urgent,status,pause_reason,created,eligible_at,source) VALUES(?,?,?,?,?,?,?,?,?,?,?)',
                       (tid,r['Title'],r['Description'],owner,json.dumps(shop_ids),0,status,reason,now+r['ordinal']/10000,eligible,'用户提供的ABC三店14天任务表'))
            db.execute('INSERT INTO task_plan_items VALUES(?,?,?,?,?,?,?,?,0)',(tid,bid,r['source_id'],r['day'],int(r['Priority']),r['Labels'],r['Project'],int(r['trigger'])))
            self.ops.event(db,dict(db.execute('SELECT * FROM tasks WHERE id=?',(tid,)).fetchone()),actor,'plan_import',None,{'source':r['source_id'],'day':r['day']})
        self.activate(db,notify=False)
        for employee in employees:self.ops.promote(db,employee['id'])
        return {'batch_id':bid,'archived':len(old),'imported':len(rows),'employee':sum(r['role']=='员工' for r in rows),'boss':sum(r['role']=='店主' for r in rows),'triggers':sum(r['trigger'] for r in rows)}
    def activate(self,db,notify=True):
        now=self.ops.clock()
        rows=db.execute("SELECT p.task_id,t.employee_id FROM task_plan_items p JOIN task_plan_batches b ON b.id=p.batch_id JOIN tasks t ON t.id=p.task_id WHERE b.active=1 AND p.activated=0 AND p.trigger=0 AND t.eligible_at<=? AND t.status!='archived'",(now,)).fetchall()
        counts={}
        for row in rows:
            self.ops.engine_job(db,row['task_id'],'create')
            db.execute('UPDATE task_plan_items SET activated=1 WHERE task_id=?',(row['task_id'],))
            if row['employee_id'] not in self.ops.base.config['supervisor_ids']:counts[row['employee_id']]=counts.get(row['employee_id'],0)+1
        if notify:
            for uid,count in counts.items():
                day=datetime.fromtimestamp(now,TZ).date().isoformat()
                self.ops.notify(db,uid,'今天的任务已安排',f'今天有{count}项计划任务，请打开工作台查看。','plan','plan:'+str(uid)+':'+day)
    def finish_boss(self,db,user,boss,tid,value):
        self.ops.require(boss,'只有老板能处理自己的任务',403)
        task=self.ops.task(db,tid,user['id'],True)
        plan=db.execute('SELECT * FROM task_plan_items WHERE task_id=?',(tid,)).fetchone()
        self.ops.require(plan is not None and task['employee_id']==user['id'],'只能处理自己的计划任务',403)
        self.ops.require(task['status'] in ('queued','paused') and task['eligible_at']<=self.ops.clock(),'该任务还不能完成',409)
        result=value.get('result','');self.ops.require(isinstance(result,str) and result.strip(),'请填写实际处理结果')
        self.ops.transition(db,task,'completed',user['id'],'owner_complete',{'result':result})
        self.ops.engine_job(db,tid,'complete')
        return {'message':'已记录你的处理结果','id':tid}
