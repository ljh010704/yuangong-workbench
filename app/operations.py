"""Persistent three-shop operations workflow; Vikunja is accessed only through its HTTP API."""
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone, time as dtime
from decimal import Decimal, InvalidOperation
import hashlib
import base64
import binascii
import io
import warnings
import json
from pathlib import Path
import secrets
import sqlite3
import threading
import time
from urllib.parse import urlencode, parse_qs
import uuid
from zoneinfo import ZoneInfo

TZ = ZoneInfo('Asia/Shanghai')
DEFAULTS = {'start_hour': 9, 'end_hour': 17, 'workdays': list(range(7)), 'reminder_minutes': 15,
            'long_task_minutes': 90}
STATES = {'queued', 'active', 'paused', 'interrupted', 'waiting', 'awaiting_ack', 'submitted', 'completed', 'cancelled'}


def stamp(value):
    return datetime.fromtimestamp(value, TZ).isoformat()


def work_seconds(start, end, settings):
    if not start or end <= start:
        return 0
    day = datetime.fromtimestamp(start, TZ).date()
    last = datetime.fromtimestamp(end, TZ).date()
    total = 0
    while day <= last:
        if day.weekday() in settings['workdays']:
            a = datetime.combine(day, dtime(settings['start_hour']), TZ).timestamp()
            b = datetime.combine(day, dtime(settings['end_hour']), TZ).timestamp()
            total += max(0, min(end, b) - max(start, a))
        day += timedelta(days=1)
    return int(total)


def next_work(now, settings):
    value = datetime.fromtimestamp(now, TZ)
    for offset in range(15):
        day = value.date() + timedelta(days=offset)
        if day.weekday() not in settings['workdays']:
            continue
        start = datetime.combine(day, dtime(settings['start_hour']), TZ).timestamp()
        end = datetime.combine(day, dtime(settings['end_hour']), TZ).timestamp()
        if now < end:
            return max(now, start)
    raise ValueError('No configured workday')


def in_work_hours(now, settings):
    # 与 next_work 的「当天即可开工」判定保持一致：工作日内 start<=now<end。
    value = datetime.fromtimestamp(now, TZ)
    if value.weekday() not in settings['workdays']:
        return False
    start = datetime.combine(value.date(), dtime(settings['start_hour']), TZ).timestamp()
    end = datetime.combine(value.date(), dtime(settings['end_hour']), TZ).timestamp()
    return start <= now < end


class Operations:
    def __init__(self, base, error, lock, clock=time.time):
        self.base, self.Error, self.lock, self.clock = base, error, lock, clock
        if base.config.get('demo_clock') and clock is time.time:
            anchor=base.config['demo_clock']
            self.clock=lambda: anchor['business_epoch']+time.time()-anchor['wall_epoch']
        self.path = base.config['operations_db']
        try:
            with self.db() as db:
                db.execute('PRAGMA journal_mode=WAL')
            db.execute('PRAGMA synchronous=NORMAL')
            db.executescript('''
                CREATE INDEX IF NOT EXISTS idx_tasks_status_emp ON tasks(status, employee_id);
                CREATE INDEX IF NOT EXISTS idx_events_task_action ON events(task_id, action, created);
                CREATE INDEX IF NOT EXISTS idx_events_created ON events(created);
                CREATE INDEX IF NOT EXISTS idx_requests_task_status ON requests(task_id, status);
                CREATE INDEX IF NOT EXISTS idx_notifs_user_due ON notifications(user_id, due_at, confirmed_at);
                CREATE INDEX IF NOT EXISTS idx_work_spans_stop ON work_spans(stop);
            ''')
        except sqlite3.Error:
            pass
        with self.db() as db:
            db.executescript('''
            CREATE TABLE IF NOT EXISTS schema_version(version INTEGER PRIMARY KEY);
            INSERT OR IGNORE INTO schema_version VALUES(1);
            CREATE TABLE IF NOT EXISTS settings(id INTEGER PRIMARY KEY CHECK(id=1), value TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS shops(id TEXT PRIMARY KEY, alias TEXT UNIQUE NOT NULL, name TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS tasks(id TEXT PRIMARY KEY, title TEXT NOT NULL, instructions TEXT NOT NULL,
                employee_id INTEGER NOT NULL, shop_ids TEXT NOT NULL, urgent INTEGER NOT NULL DEFAULT 0,
                status TEXT NOT NULL, progress TEXT NOT NULL DEFAULT '', pause_reason TEXT NOT NULL DEFAULT '',
                interrupted_by TEXT, active_since REAL, elapsed_seconds INTEGER NOT NULL DEFAULT 0,
                created REAL NOT NULL, eligible_at REAL NOT NULL, engine_id INTEGER, source TEXT NOT NULL);
            CREATE UNIQUE INDEX IF NOT EXISTS one_active_per_employee ON tasks(employee_id) WHERE status='active';
            CREATE INDEX IF NOT EXISTS tasks_employee_status ON tasks(employee_id,status);
            CREATE INDEX IF NOT EXISTS tasks_status_created ON tasks(status,created);
            CREATE TABLE IF NOT EXISTS requests(id TEXT PRIMARY KEY, task_id TEXT NOT NULL, employee_id INTEGER NOT NULL,
                kind TEXT NOT NULL, urgent INTEGER NOT NULL, summary TEXT NOT NULL, detail TEXT NOT NULL,
                status TEXT NOT NULL, created REAL NOT NULL, reply TEXT, decision TEXT, replied_by INTEGER, replied_at REAL);
            CREATE TABLE IF NOT EXISTS review_views(request_id TEXT NOT NULL, user_id INTEGER NOT NULL,
                token TEXT NOT NULL, viewed_at REAL NOT NULL, PRIMARY KEY(request_id,user_id));
            CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY, task_id TEXT, actor_id INTEGER NOT NULL,
                action TEXT NOT NULL, before_state TEXT, after_state TEXT, detail TEXT NOT NULL, created REAL NOT NULL);
            CREATE TABLE IF NOT EXISTS work_spans(id INTEGER PRIMARY KEY, task_id TEXT NOT NULL, start REAL NOT NULL, stop REAL NOT NULL);
            CREATE INDEX IF NOT EXISTS work_spans_task ON work_spans(task_id);
            CREATE TABLE IF NOT EXISTS notifications(id TEXT PRIMARY KEY, user_id INTEGER NOT NULL, task_id TEXT,
                request_id TEXT, kind TEXT NOT NULL, title TEXT NOT NULL, body TEXT NOT NULL,
                created REAL NOT NULL, due_at REAL NOT NULL, available_at REAL, attempted_at REAL,
                push_status TEXT NOT NULL DEFAULT 'not_configured', attempts INTEGER NOT NULL DEFAULT 0,
                confirmed_at REAL, reminder_sent_at REAL, dedupe TEXT UNIQUE NOT NULL);
            CREATE TABLE IF NOT EXISTS push_subscriptions(id TEXT PRIMARY KEY, user_id INTEGER NOT NULL,
                subscription TEXT NOT NULL, created REAL NOT NULL, enabled INTEGER NOT NULL DEFAULT 1);
            CREATE TABLE IF NOT EXISTS engine_outbox(id INTEGER PRIMARY KEY, task_id TEXT NOT NULL, action TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'pending', attempts INTEGER NOT NULL DEFAULT 0,
                next_attempt REAL NOT NULL, last_error TEXT, UNIQUE(task_id,action));
            CREATE TABLE IF NOT EXISTS idempotency(user_id INTEGER NOT NULL, key TEXT NOT NULL, digest TEXT NOT NULL,
                response TEXT NOT NULL, created REAL NOT NULL, PRIMARY KEY(user_id,key));
            CREATE TABLE IF NOT EXISTS dispatch_groups(id TEXT PRIMARY KEY,actor INTEGER NOT NULL,created REAL NOT NULL);
            CREATE TABLE IF NOT EXISTS dispatch_group_tasks(group_id TEXT NOT NULL,task_id TEXT NOT NULL,PRIMARY KEY(group_id,task_id));
            CREATE TABLE IF NOT EXISTS manual_task_deadlines(task_id TEXT PRIMARY KEY,deadline_at REAL NOT NULL);
            CREATE INDEX IF NOT EXISTS events_task_created ON events(task_id,created);
            CREATE INDEX IF NOT EXISTS requests_employee_status ON requests(employee_id,status);
            ''')
            db.executescript('''
            CREATE TABLE IF NOT EXISTS task_discussions(id TEXT PRIMARY KEY, task_id TEXT NOT NULL, actor_id INTEGER NOT NULL, text TEXT NOT NULL, created REAL NOT NULL);
            CREATE TABLE IF NOT EXISTS discussion_images(id TEXT PRIMARY KEY, discussion_id TEXT NOT NULL, mime TEXT NOT NULL, data BLOB NOT NULL, FOREIGN KEY(discussion_id) REFERENCES task_discussions(id));
            CREATE TABLE IF NOT EXISTS task_issue_links(task_id TEXT PRIMARY KEY,source_task_id TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS issue_deadlines(task_id TEXT PRIMARY KEY,deadline_at REAL NOT NULL,alerted INTEGER NOT NULL DEFAULT 0);
            CREATE TABLE IF NOT EXISTS request_reply_images(request_id TEXT NOT NULL,image_id TEXT NOT NULL,PRIMARY KEY(request_id,image_id));
            ''')
            db.execute('INSERT OR IGNORE INTO settings VALUES(1,?)', (json.dumps(DEFAULTS),))
            if 'urgent' not in [r[1] for r in db.execute('PRAGMA table_info(notifications)')]:
                db.execute('ALTER TABLE notifications ADD COLUMN urgent INTEGER NOT NULL DEFAULT 0')
            if 'active_schedule' not in [r[1] for r in db.execute('PRAGMA table_info(tasks)')]:
                db.execute("ALTER TABLE tasks ADD COLUMN active_schedule TEXT NOT NULL DEFAULT '{}'")
            if 'schedule' not in [r[1] for r in db.execute('PRAGMA table_info(work_spans)')]:
                db.execute("ALTER TABLE work_spans ADD COLUMN schedule TEXT NOT NULL DEFAULT '{}'")
            if 'employee_id' not in [r[1] for r in db.execute('PRAGMA table_info(work_spans)')]:
                db.execute('ALTER TABLE work_spans ADD COLUMN employee_id INTEGER')
            db.execute('INSERT OR IGNORE INTO schema_version VALUES(2)')
            for alias, name in [('A', '赖胖子零食铺'), ('B', '万客来零食精选小铺'), ('C', '三七食品创意屋')]:
                db.execute('INSERT OR IGNORE INTO shops VALUES(?,?,?)', (str(uuid.uuid5(uuid.NAMESPACE_URL, 'douyin-pilot-shop/'+alias)), alias, name))

        from notification_provider import NotificationDelivery
        self.delivery = NotificationDelivery(self)
        from business import Business
        self.business = Business(self)
        from task_plan import TaskPlan
        self.plan = TaskPlan(self)
        from staff_leave import StaffLeave
        self.leave = StaffLeave(self)
        from daily_work import DailyWork
        self.daily = DailyWork(self)
        from product_exceptions import ProductExceptions
        self.product_exceptions = ProductExceptions(self)
        from v4_migration import Migration
        self.migration = Migration(self)
        from selection import Selection
        self.selection = Selection(self)
        from employee_applications import EmployeeApplications
        self.applications = EmployeeApplications(self)
        from quality import Quality
        self.quality = Quality(self)

    @contextmanager
    def db(self):
        db = sqlite3.connect(self.path, timeout=20)
        db.row_factory = sqlite3.Row
        db.execute('PRAGMA foreign_keys=ON')
        db.execute('PRAGMA busy_timeout=20000')
        db.execute('PRAGMA synchronous=NORMAL')
        db.execute('PRAGMA temp_store=MEMORY')
        db.execute('PRAGMA cache_size=-16000')
        try:
            with db:
                yield db
        finally:
            db.close()

    def settings(self, db):
        return json.loads(db.execute('SELECT value FROM settings WHERE id=1').fetchone()[0])

    def require(self, condition, text, status=400):
        if not condition:
            raise self.Error(text, status)

    def protected_current(self,db,task):
        kind=db.execute('SELECT kind FROM business_tasks WHERE task_id=?',(task['id'],)).fetchone()
        daily=self.daily.get(db,task['id'])
        return bool(kind and kind['kind'] in ('purchase','customer','aftersale_check','aftersale_case')) or bool(daily and daily['kind'] in (1,2))

    def event(self, db, task, actor, action, before, detail=None):
        db.execute('INSERT INTO events(task_id,actor_id,action,before_state,after_state,detail,created) VALUES(?,?,?,?,?,?,?)',
                   (task['id'] if task else None, actor, action, before, task['status'] if task else None,
                    json.dumps(detail or {}, ensure_ascii=False), self.clock()))

    def task(self, db, task_id, actor, supervisor):
        task = db.execute('SELECT * FROM tasks WHERE id=?', (task_id,)).fetchone()
        self.require(task is not None and task['status'] != 'archived', '任务不存在', 404)
        task = dict(task)
        self.require(supervisor or task['employee_id'] == actor, '无权访问其他员工的任务', 403)
        return task

    def transition(self, db, task, state, actor, action, detail=None, stop_at=None):
        before = task['status']
        now = self.clock()
        if before == 'active':
            start = task['active_since']
            schedule = json.loads(task.get('active_schedule') or '{}') or self.settings(db)
            stop = min(now, max(start, stop_at)) if stop_at is not None and start is not None else now
            task['elapsed_seconds'] += self.leave.working_seconds(db,task['employee_id'],start,stop,schedule) if start is not None else 0
            if start is not None:
                db.execute('INSERT INTO work_spans(task_id,start,stop,schedule,employee_id) VALUES(?,?,?,?,?)', (task['id'], start, stop,json.dumps(schedule),task['employee_id']))
        task.update(status=state, active_since=now if state == 'active' else None,
                    active_schedule=json.dumps(self.settings(db)) if state=='active' else '{}')
        db.execute('UPDATE tasks SET status=?,active_since=?,elapsed_seconds=?,progress=?,pause_reason=?,interrupted_by=?,active_schedule=? WHERE id=?',
                   (state, task['active_since'], task['elapsed_seconds'], task['progress'], task['pause_reason'], task['interrupted_by'],task['active_schedule'], task['id']))
        self.event(db, task, actor, action, before, detail)

    def promote(self, db, employee, finished=None):
        today=datetime.fromtimestamp(self.clock(),TZ).date().isoformat()
        if self.leave.is_off(db,employee,today):return
        if db.execute("SELECT 1 FROM tasks WHERE employee_id=? AND status='active'", (employee,)).fetchone():
            return
        row = db.execute("SELECT * FROM tasks WHERE employee_id=? AND status='interrupted' AND interrupted_by LIKE 'leave:%' ORDER BY created LIMIT 1",(employee,)).fetchone()
        if finished and row is None:
            row = db.execute("SELECT * FROM tasks WHERE employee_id=? AND status='interrupted' AND interrupted_by=? ORDER BY created DESC LIMIT 1", (employee, finished)).fetchone()
        if row is None:
            order="urgent DESC,created,id"
            if self.base.config.get('business_enabled'):
                order="urgent DESC,CASE (SELECT kind FROM business_tasks b WHERE b.task_id=tasks.id) WHEN 'aftersale_check' THEN 0 WHEN 'customer' THEN 1 WHEN 'purchase' THEN 2 WHEN 'aftersale_case' THEN 3 WHEN 'selection' THEN 4 WHEN 'listing' THEN 5 ELSE 6 END,COALESCE((SELECT due_at FROM business_tasks b WHERE b.task_id=tasks.id),CASE WHEN EXISTS(SELECT 1 FROM daily_work_tasks d WHERE d.task_id=tasks.id) THEN eligible_at ELSE created END),COALESCE((SELECT s.alias FROM shops s JOIN business_tasks b ON b.shop_id=s.id WHERE b.task_id=tasks.id),''),created,id"
            row = db.execute("SELECT * FROM tasks WHERE employee_id=? AND status='queued' AND eligible_at<=? ORDER BY "+order+" LIMIT 1", (employee, self.clock())).fetchone()
        if row:
            task = dict(row)
            task['interrupted_by'] = None
            self.transition(db, task, 'active', employee, 'resume' if task['status']=='interrupted' else 'start', {'source': '工作台分配'})

    def notify(self, db, user, title, body, kind, dedupe, task=None, request=None, urgent=False):
        settings = self.settings(db)
        now = self.clock()
        immediate_station = bool(self.base.config.get('notification_config_file'))
        # Boss reminders are station-only. Urgent notifications arrive at once during work hours,
        # otherwise (incl. night) they follow the employee's next working moment — no night pushes.
        due = now if user in self.base.config['supervisor_ids'] or (urgent and in_work_hours(now,settings)) else self.leave.next_work(db,user,now,settings)
        db.execute('INSERT OR IGNORE INTO notifications(id,user_id,task_id,request_id,kind,title,body,created,due_at,dedupe,urgent,available_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)',
                   (str(uuid.uuid4()), user, task, request, kind, title, body, now, due, dedupe,int(urgent),now if immediate_station or due<=now else None))

    def request(self, db, task, kind, summary, detail, urgent=False):
        rid = str(uuid.uuid4())
        db.execute('INSERT INTO requests(id,task_id,employee_id,kind,urgent,summary,detail,status,created) VALUES(?,?,?,?,?,?,?,?,?)',
                   (rid, task['id'], task['employee_id'], kind, int(urgent), summary, json.dumps(detail, ensure_ascii=False), 'pending', self.clock()))
        for boss in self.base.config['supervisor_ids']:
            self.notify(db, boss, summary, '员工提交了待处理事项', 'request', 'request:'+rid+':'+str(boss), task['id'], rid, urgent=urgent)
        return rid

    def engine_job(self, db, task_id, action):
        db.execute('INSERT INTO engine_outbox(task_id,action,next_attempt) VALUES(?,?,?) ON CONFLICT(task_id,action) DO UPDATE SET status=\'pending\',next_attempt=excluded.next_attempt',
                   (task_id, action, self.clock()))

    def validate_product(self, detail):
        self.require(isinstance(detail, dict), '请填写商品完整信息')
        for key in ('product_name', 'sku', 'employee_advice'):
            self.require(isinstance(detail.get(key), str) and detail[key].strip(), '缺少商品字段：'+key)
        self.require(isinstance(detail.get('costs'), dict), '请填写成本明细，未知费用明确留空')
        self.require(detail['costs'].get('sale_price') is not None, '请填写当前售价')
        for key in ('sale_price','purchase_cost','platform_fee','fulfillment_cost','advertising_cost'):
            self.require(key in detail['costs'], '缺少成本字段：'+key)
            value = detail['costs'][key]
            if value is None:
                continue
            try:
                amount = Decimal(str(value))
                self.require(amount.is_finite() and amount >= 0, '无效成本金额：'+key)
            except InvalidOperation:
                raise self.Error('无效成本金额：'+key, 400)
        detail['source'] = '员工填报；未核实费用不等于零'

    def mutate(self, db, user, boss, method, path, value):
        uid = user['id']
        parts=path.strip('/').split('/')
        if path.startswith('/selection/'):return self.selection.mutate(db,user,boss,path,value)
        if path.startswith('/applications/'):return self.applications.mutate(db,user,boss,path,value)
        if path=='/quality/review':return self.quality.review(db,user,boss,value)
        if path=='/dispatches':
            self.require(boss,'只有老板可以派单',403)
            employees=value.get('employee_ids');shops=value.get('shop_ids',[])
            self.require(isinstance(employees,list) and employees and all(type(e) is int and e in [x['id'] for x in self.base.config['employees']] for e in employees) and len(employees)==len(set(employees)),'请选择有效员工')
            self.require(isinstance(shops,list) and all(isinstance(s,str) for s in shops) and len(shops)==len(set(shops)),'店铺选择无效')
            title=value.get('title','');instructions=value.get('instructions','')
            self.require(isinstance(title,str) and bool(title.strip()) and isinstance(instructions,str),'请填写任务说明')
            deadline=value.get('deadline_at');deadline=self.business.time(deadline,'截止时间') if deadline else None
            self.require(deadline is None or deadline>self.clock(),'截止时间必须晚于现在')
            group=str(uuid.uuid4());db.execute('INSERT INTO dispatch_groups VALUES(?,?,?)',(group,uid,self.clock()))
            assigned=[]
            for employee in employees:
                mine=[]
                for sid in shops:
                    shop=self.business.shop(db,sid,0,True,True)
                    if shop['employee_id']==employee or self.leave.covers(db,employee,sid,self.business.day()):mine.append(sid)
                self.require(not shops or bool(mine),'所选员工没有所选店铺的权限')
                task=self.mutate(db,user,boss,method,'/tasks',{'title':title,'instructions':instructions.strip() or title,'employee_id':employee,'shop_ids':mine,'urgent':value.get('urgent',False),'allow_no_shop':True})
                db.execute('INSERT INTO dispatch_group_tasks VALUES(?,?)',(group,task['id']));assigned.append(task['id'])
                if deadline is not None:db.execute('INSERT INTO manual_task_deadlines VALUES(?,?)',(task['id'],deadline))
            return {'id':group,'tasks':assigned,'message':'已分别派发给'+str(len(assigned))+'名员工'}
        if len(parts)==3 and parts[0]=='dispatches' and parts[2]=='manage':
            self.require(boss,'只有老板可以调整派单',403)
            tid=parts[1];task=self.task(db,tid,uid,True)
            self.require(db.execute('SELECT 1 FROM dispatch_group_tasks WHERE task_id=?',(tid,)).fetchone() is not None,'只能调整临时派单',403)
            self.require(task['status'] in ('queued','active','paused','interrupted'),'当前状态不能调整，请先处理待验收或求助事项',409)
            if value.get('cancel') is True:
                reason=value.get('reason','');self.require(isinstance(reason,str) and bool(reason.strip()) and len(reason)<=500,'取消任务请填写原因')
                self.transition(db,task,'cancelled',uid,'cancel',{'reason':reason.strip()});self.engine_job(db,tid,'cancel')
                for n in db.execute('SELECT id FROM notifications WHERE task_id=? AND confirmed_at IS NULL',(tid,)).fetchall():
                    db.execute('INSERT OR IGNORE INTO notification_retractions VALUES(?,?,?)',(n['id'],'任务已取消',self.clock()))
                    db.execute("UPDATE notification_delivery SET status='cancelled',last_error='任务已取消' WHERE notification_id=? AND status IN ('pending','retry','blocked')",(n['id'],))
                self.notify(db,task['employee_id'],'临时任务已取消',reason.strip(),'dispatch','task-cancel:'+tid,tid)
                self.promote(db,task['employee_id'],finished=tid)
                return {'message':'任务已取消，原记录和进度保留'}
            executor=value.get('employee_id',task['employee_id']);self.require(type(executor) is int and executor in [e['id'] for e in self.base.config['employees']],'请选择有效的执行员工')
            reassigned=executor!=task['employee_id']
            if reassigned:
                shops=json.loads(task['shop_ids'])
                if self.base.config.get('business_enabled'):self.business.validate_assignment(db,shops,executor)
                previous=task['employee_id']
                if task['status'] in ('active','interrupted'):
                    task['interrupted_by']=None;self.transition(db,task,'queued',uid,'dispatch_handoff')
                self.event(db,task,uid,'dispatch_reassigned',task['status'],{'previous_employee_id':previous,'new_employee_id':executor,'progress':task['progress']})
                db.execute('UPDATE tasks SET employee_id=? WHERE id=?',(executor,tid));self.engine_job(db,tid,'assign')
                for n in db.execute('SELECT id FROM notifications WHERE task_id=? AND user_id=? AND confirmed_at IS NULL',(tid,previous)).fetchall():
                    db.execute('INSERT OR IGNORE INTO notification_retractions VALUES(?,?,?)',(n['id'],'任务已交接',self.clock()))
                    db.execute("UPDATE notification_delivery SET status='cancelled',last_error='任务已交接' WHERE notification_id=? AND status IN ('pending','retry','blocked')",(n['id'],))
                self.notify(db,executor,'接手临时任务：'+task['title'],'请查看已有进度及交付要求。','dispatch','dispatch-handoff:'+tid+':'+str(executor)+':'+str(self.clock()),tid)
                self.promote(db,previous,finished=tid);task['employee_id']=executor
            urgent=value.get('urgent',bool(task['urgent']));self.require(type(urgent) is bool,'优先级无效')
            deadline=value.get('deadline_at');deadline=self.business.time(deadline,'截止时间') if deadline else None
            self.require(deadline is None or deadline>self.clock(),'截止时间必须晚于现在')
            db.execute('UPDATE tasks SET urgent=? WHERE id=?',(int(urgent),tid))
            if deadline is None:db.execute('DELETE FROM manual_task_deadlines WHERE task_id=?',(tid,))
            else:db.execute('INSERT INTO manual_task_deadlines VALUES(?,?) ON CONFLICT(task_id) DO UPDATE SET deadline_at=excluded.deadline_at',(tid,deadline))
            self.event(db,task,uid,'dispatch_updated',task['status'],{'urgent_before':bool(task['urgent']),'urgent_after':urgent,'deadline_at':deadline});self.engine_job(db,tid,'update')
            if urgent and task['status']=='queued' and task['eligible_at']<=self.clock():
                active=db.execute("SELECT * FROM tasks WHERE employee_id=? AND status='active'",(task['employee_id'],)).fetchone()
                if active and not self.protected_current(db,active):
                    current=dict(active);current['interrupted_by']=tid;self.transition(db,current,'interrupted',uid,'interrupt',{'urgent_task':tid,'reason':'老板将任务改为紧急'})
                self.promote(db,task['employee_id'])
            if reassigned:self.promote(db,executor)
            return {'message':'临时任务已更新'}
        if len(parts)==3 and parts[0]=='startup' and parts[2]=='complete':return self.daily.complete_owner(db,user,boss,parts[1],value)
        if path=='/v4/migration/apply':return self.migration.apply(db,user,boss,value)
        if path=='/daily/settings':return self.daily.set_schedule(db,user,boss,value)
        if path=='/v4/product-exceptions':return self.product_exceptions.create(db,user,boss,value)
        if path=='/leave/grant':return self.leave.grant(db,user,boss,value)
        if path=='/leave/book':return self.leave.book(db,user,boss,value)
        if path=='/leave/cancel':return self.leave.cancel(db,user,boss,value)
        if len(parts)==3 and parts[0]=='tasks' and parts[2]=='discussion':
            task=self.task(db,parts[1],uid,boss)
            message=value.get('text','');pictures=value.get('images',[])
            self.require(isinstance(message,str) and len(message)<=5000 and isinstance(pictures,list) and len(pictures)<=4,'内容过长或图片超过4张')
            self.require(message.strip() or pictures,'请填写文字或选择图片')
            images=[];total=0
            for picture in pictures:
                self.require(isinstance(picture,dict) and set(picture)=={'mime','base64'},'图片格式无效')
                mime=picture['mime'];encoded=picture['base64']
                self.require(mime in ('image/png','image/jpeg','image/webp') and isinstance(encoded,str) and len(encoded)<=1400000,'只支持每张不超过1MB的PNG、JPEG或WebP图片')
                try:raw=base64.b64decode(encoded,validate=True)
                except (binascii.Error,ValueError):raise self.Error('图片内容无效',400)
                valid=(mime=='image/png' and raw.startswith(b'\x89PNG\r\n\x1a\n')) or (mime=='image/jpeg' and raw.startswith(b'\xff\xd8\xff')) or (mime=='image/webp' and raw[:4]==b'RIFF' and raw[8:12]==b'WEBP')
                self.require(valid and 0<len(raw)<=1048576,'图片类型或大小不正确')
                try:
                    from PIL import Image
                except ImportError:raise self.Error('图片校验组件不可用，请联系管理员',503)
                try:
                    with warnings.catch_warnings():
                        warnings.simplefilter('error', Image.DecompressionBombWarning)
                        with Image.open(io.BytesIO(raw)) as image:
                            self.require(image.format=={'image/png':'PNG','image/jpeg':'JPEG','image/webp':'WEBP'}[mime] and image.width*image.height<=20000000,'图片格式或尺寸不正确')
                            image.verify()
                except (OSError,ValueError,SyntaxError,Image.DecompressionBombError,Image.DecompressionBombWarning):raise self.Error('图片文件损坏或尺寸过大',400)
                total+=len(raw);images.append((mime,raw))
            self.require(total<=2*1048576,'每次图片总大小不能超过2MB')
            mid=str(uuid.uuid4());now=self.clock()
            db.execute('INSERT INTO task_discussions VALUES(?,?,?,?,?)',(mid,task['id'],uid,message.strip(),now))
            for mime,raw in images:db.execute('INSERT INTO discussion_images VALUES(?,?,?,?)',(str(uuid.uuid4()),mid,mime,raw))
            self.event(db,task,uid,'discussion',task['status'],{'discussion_id':mid,'image_count':len(images)})
            return {'message':'图文记录已保存','id':mid}
        if len(parts)==3 and parts[0]=='daily' and parts[2]=='draft':return self.daily.draft(db,user,boss,parts[1],value)
        if len(parts)==3 and parts[0]=='daily' and parts[2]=='submit':return self.daily.submit(db,user,boss,parts[1],value)
        if len(parts)==3 and parts[0]=='daily' and parts[2]=='afternoon':return self.daily.afternoon(db,user,boss,parts[1],value)
        if path.startswith('/business'):return self.business.mutate(db,user,boss,path,value)
        if path.startswith('/plan/owner-complete/'):
            return self.plan.finish_boss(db,user,boss,path.rsplit('/',1)[-1],value)
        if path == '/tasks' and method == 'POST':
            self.require(boss, '只有老板可以派单', 403)
            title, instructions = value.get('title',''), value.get('instructions','')
            self.require(isinstance(title,str) and 0 < len(title.strip()) <= 250, '请填写不超过250字的任务名称')
            self.require(isinstance(instructions,str) and instructions.strip(), '请填写任务操作说明')
            employee = value.get('employee_id')
            self.require(employee in [e['id'] for e in self.base.config['employees']], '请选择已配置的员工')
            shops = value.get('shop_ids')
            known = {r['id'] for r in db.execute('SELECT id FROM shops')}
            self.require(isinstance(shops,list) and (shops or value.get('allow_no_shop') is True) and all(s in known for s in shops), '请使用有效的店铺ID')
            if self.base.config.get('business_enabled'):self.business.validate_assignment(db,shops,employee)
            urgent = value.get('urgent',False)
            self.require(isinstance(urgent,bool), '紧急标记格式不正确')
            now, tid = self.clock(), str(uuid.uuid4())
            # 紧急任务：工作时段内立即激活插队；夜间一律排到下一工作时段开始，不深夜打扰。
            eligible = now if urgent and in_work_hours(now,self.settings(db)) else next_work(now,self.settings(db))
            db.execute('INSERT INTO tasks(id,title,instructions,employee_id,shop_ids,urgent,status,created,eligible_at,source) VALUES(?,?,?,?,?,?,?,?,?,?)',
                       (tid,title.strip(),instructions,employee,json.dumps(shops),int(urgent),'queued',now,eligible,self.base.config.get('data_source','隔离模拟试点')))
            task = self.task(db,tid,uid,True)
            self.event(db,task,uid,'dispatch',None,{'urgent':urgent})
            self.engine_job(db,tid,'create')
            self.notify(db,employee,'新任务：'+title,instructions,'dispatch','dispatch:'+tid,tid,urgent=urgent)
            if urgent and eligible <= now:
                active=db.execute("SELECT * FROM tasks WHERE employee_id=? AND status='active'",(employee,)).fetchone()
                if active:
                    active=dict(active)
                    if self.protected_current(db,active):
                        self.event(db,active,uid,'urgent_queued',active['status'],{'urgent_task':tid,'reason':'当前订单、客服或售后任务需先处理'})
                    else:
                        active['interrupted_by']=tid
                        self.transition(db,active,'interrupted',uid,'interrupt',{'urgent_task':tid,'reason':'紧急任务插队'})
            self.promote(db,employee)
            return {'id':tid,'message':'任务已创建，通知已安排','engine_sync':'pending'}
        parts=path.strip('/').split('/')
        if len(parts)==3 and parts[0]=='tasks':
            tid,action=parts[1:];task=self.task(db,tid,uid,boss)
            self.require(not boss,'员工执行任务，老板在待处理区验收',403)
            daily_info=self.daily.get(db,tid)
            early=action=='start' and daily_info is not None and daily_info['kind'] in (4,7) and daily_info['day']<=datetime.fromtimestamp(self.clock(),TZ).date().isoformat()
            self.require(task['eligible_at']<=self.clock() or early,'任务尚未到计划日期',409)
            if action=='start':
                daily=self.daily.get(db,tid);self.require(daily is not None and task['status']=='queued','该任务暂不可主动开始',409)
                self.require(not self.leave.is_off(db,uid,datetime.fromtimestamp(self.clock(),TZ).date().isoformat()),'休息日不能启动普通任务',409)
                self.require(task['eligible_at']<=self.clock() or daily['kind'] in (4,7),'尚未到任务计划时间',409)
                self.require(not db.execute("SELECT 1 FROM tasks WHERE employee_id=? AND status='active'",(uid,)).fetchone(),'请先完成或暂缓当前任务',409)
                self.transition(db,task,'active',uid,'start',{'source':'员工选择'})
            elif action=='pause':
                self.require(task['status']=='active','仅当前任务可暂缓',409)
                reason,progress=value.get('reason',''),value.get('progress','')
                self.require(isinstance(reason,str) and reason.strip() and isinstance(progress,str) and progress.strip(),'请填写暂缓原因和已知进度')
                task.update(pause_reason=reason,progress=progress)
                self.transition(db,task,'paused',uid,'pause',{'reason':reason,'progress':progress})
            elif action=='resume':
                self.require(task['status'] in ('paused','interrupted'),'该任务暂不可恢复',409)
                active=db.execute("SELECT * FROM tasks WHERE employee_id=? AND status='active'",(uid,)).fetchone()
                if active:
                    self.require(self.daily.get(db,tid) is None,'请先完成或暂缓当前任务，再恢复另一项',409)
                    self.require(not self.protected_current(db,active),'请先完成或暂缓当前订单、客服或售后工作',409)
                    active=dict(active);active['interrupted_by']=tid
                    self.transition(db,active,'interrupted',uid,'interrupt',{'reason':'恢复另一项任务','resume_after':tid})
                task['interrupted_by']=None
                self.transition(db,task,'active',uid,'resume',{'progress':task['progress']})
            elif action=='complete':
                self.require(self.daily.get(db,tid) is None,'日常任务请使用专属结果表单',409)
                self.require(task['status']=='active','该任务不是当前进行中的任务',409)
                execution=db.execute("SELECT 1 FROM product_exceptions WHERE execution_task=? AND status='executing'",(tid,)).fetchone()
                note=value.get('result','' if execution else '已按操作说明完成，请老板验收。')
                self.require(isinstance(note,str) and 0<len(note.strip())<=2000,'请写明实际操作结果')
                self.business.before_complete(db,task)
                self.transition(db,task,'submitted',uid,'complete',{'result':note})
                self.request(db,task,'completion',task['title']+' · 待验收',{'result':note})
            elif action=='problem':
                self.require(task['status']=='active','仅当前任务可提交求助',409)
                kind=value.get('kind','help');detail=value.get('detail',{})
                self.require(kind in ('help','approval','aftersale'),'问题类型不正确')
                summary=value.get('summary','')
                self.require(isinstance(summary,str) and summary.strip(),'请填写问题说明')
                self.require(isinstance(detail,dict),'详情格式不正确')
                if kind=='approval':self.validate_product(detail)
                urgent=value.get('urgent',False)
                self.require(type(urgent) is bool,'紧急标记格式不正确')
                if 'evidence_ids' in detail:self.daily.validate_evidence(db,task['id'],detail['evidence_ids'])
                daily=self.daily.get(db,tid)
                if daily:
                    now=self.clock();issue=str(uuid.uuid4());detail['evidence_task_id']=tid
                    shops=json.loads(task['shop_ids']);shop=detail.get('shop_id')
                    if daily['kind'] in (1,2,4,7):self.require(isinstance(shop,str) and shop in shops,'请为异常选择本次负责的店铺',400)
                    elif shop is not None:self.require(isinstance(shop,str) and shop in shops,'异常店铺不属于本任务',403)
                    issue_shops=[shop] if shop else shops;raw_deadline=detail.get('deadline_at');deadline=None
                    if raw_deadline not in (None,''):
                        deadline=self.business.time(raw_deadline,'实际截止时间');detail['deadline_at']=deadline
                    else:detail['deadline_at']=None
                    imminent=deadline is not None and deadline-now<=self.business.settings(db)['deadline_warning_minutes']*60
                    urgent=urgent or imminent
                    db.execute('INSERT INTO tasks(id,title,instructions,employee_id,shop_ids,urgent,status,created,eligible_at,source) VALUES(?,?,?,?,?,?,?,?,?,?)',(issue,'异常跟进 · '+summary.strip(),summary.strip(),uid,json.dumps(issue_shops),int(kind=='aftersale' or urgent),'waiting',now,now,'V4日常任务产生的独立异常'))
                    db.execute('INSERT INTO task_issue_links VALUES(?,?)',(issue,tid));child=self.task(db,issue,uid,False);self.event(db,child,uid,'problem',None,{'kind':kind,'summary':summary,'source_task':tid});self.engine_job(db,issue,'create')
                    rid=self.request(db,child,kind,summary,detail,urgent=kind=='aftersale' or urgent)
                    if deadline is not None:db.execute('INSERT INTO issue_deadlines VALUES(?,?,?)',(issue,deadline,int(imminent)))
                    return {'id':issue,'request_id':rid,'status':'waiting','message':'已创建独立跟进事项，当前巡检继续'}
                self.transition(db,task,'waiting',uid,'problem',{'kind':kind,'summary':summary})
                self.request(db,task,kind,summary,detail,urgent=kind=='aftersale' or urgent)
            else:
                raise self.Error('任务操作不存在',404)
            if action not in ('resume','start'):self.promote(db,uid,finished=tid)
            return {'id':tid,'status':task['status'],'message':'操作已保存'}
        if len(parts)==3 and parts[0]=='notifications' and parts[2]=='ack':
            n=db.execute('SELECT * FROM notifications WHERE id=? AND user_id=?',(parts[1],uid)).fetchone()
            self.require(n is not None,'消息不存在',404)
            self.require(not db.execute('SELECT 1 FROM notification_handoffs WHERE notification_id=?',(n['id'],)).fetchone(),'消息已随案件交接，请查看最新安排',409)
            self.require(not db.execute('SELECT 1 FROM notification_retractions WHERE notification_id=?',(n['id'],)).fetchone(),'消息已撤回，请查看最新安排',409)
            self.require(n['available_at'] is not None,'消息尚未到提醒时段',409)
            if n['confirmed_at'] is None:
                db.execute('UPDATE notifications SET confirmed_at=? WHERE id=?',(self.clock(),n['id']))
                task=self.task(db,n['task_id'],uid,boss) if n['task_id'] else None
                self.event(db,task,uid,'ack',task['status'] if task else None,{'notification_id':n['id'],'kind':n['kind']})
                if n['request_id'] and task and task['status']=='awaiting_ack':
                    self.transition(db,task,'queued',uid,'reply_received',{'request_id':n['request_id']})
                    if task['urgent']:
                        active=db.execute("SELECT * FROM tasks WHERE employee_id=? AND status='active'",(uid,)).fetchone()
                        if active and not self.protected_current(db,active):
                            active=dict(active);active['interrupted_by']=task['id']
                            self.transition(db,active,'interrupted',uid,'interrupt',{'reason':'紧急任务的老板回复已确认'})
                    self.promote(db,uid)
            return {'message':'已确认收到','confirmed_at':stamp(n['confirmed_at'] or self.clock())}
        if len(parts)==3 and parts[0]=='requests' and parts[2]=='reply':
            self.require(boss,'员工不能审批或回复老板专属事项',403)
            row=db.execute('SELECT * FROM requests WHERE id=?',(parts[1],)).fetchone()
            self.require(row is not None,'申请不存在',404);r=dict(row)
            self.require(r['status']=='pending','该事项已经处理',409)
            reply_images=value.get('reply_evidence_ids',[])
            source=json.loads(r['detail']).get('evidence_task_id',r['task_id'])
            self.daily.validate_evidence(db,source,reply_images)
            for image in reply_images:db.execute('INSERT OR IGNORE INTO request_reply_images VALUES(?,?)',(r['id'],image))
            if json.loads(r['detail']).get('v4_exception'):return self.product_exceptions.decide(db,user,r,value)
            decision,note=value.get('decision'),value.get('note','')
            self.require(decision in ('approve','reject','reply') and isinstance(note,str) and note.strip(),'请选择处理方式并填写意见')
            if r['kind']=='approval':
                viewed=db.execute('SELECT token FROM review_views WHERE request_id=? AND user_id=?',(r['id'],uid)).fetchone()
                self.require(viewed is not None and secrets.compare_digest(value.get('view_token',''),viewed['token']),'请先打开完整商品及成本详情再审批',403)
            task=self.task(db,r['task_id'],uid,True)
            if r['kind']=='completion' and decision=='approve':
                self.business.before_approve(db,task)
                self.transition(db,task,'completed',uid,'approve',{'note':note,'request_id':r['id']});self.engine_job(db,task['id'],'complete');self.product_exceptions.complete(db,task['id']);self.daily.coverage_complete(db,task['id']);self.daily.startup_decision(db,task['id'],True)
                self.applications.completed(db,task['id'],uid)
            else:
                if r['kind']=='completion':self.daily.startup_decision(db,task['id'],False)
                self.transition(db,task,'awaiting_ack',uid,'reply',{'note':note,'decision':decision,'request_id':r['id']})
            db.execute('UPDATE requests SET status=\'resolved\',reply=?,decision=?,replied_by=?,replied_at=? WHERE id=?',(note,decision,uid,self.clock(),r['id']))
            self.business.on_reply(db,r,decision,uid)
            case=db.execute('SELECT owner_id FROM aftersale_cases WHERE task_id=?',(task['id'],)).fetchone()
            issue=db.execute('SELECT 1 FROM task_issue_links WHERE task_id=?',(task['id'],)).fetchone()
            recipient=case['owner_id'] if case else task['employee_id'] if issue else r['employee_id']
            self.notify(db,recipient,'老板回复：'+r['summary'],note,'reply','reply:'+r['id'],task['id'],r['id'],urgent=bool(r['urgent']))
            return {'id':r['id'],'message':'回复已保存，员工通知已安排'}
        if path=='/settings' and method=='POST':
            self.require(boss,'只有老板可配置工作时段',403)
            settings=self.settings(db)
            self.require(not set(value)-set(DEFAULTS),'未知配置项')
            settings.update(value)
            self.require(type(settings['start_hour']) is int and type(settings['end_hour']) is int and 0<=settings['start_hour']<settings['end_hour']<=23,'工作时段无效')
            self.require(isinstance(settings['workdays'],list) and settings['workdays'] and all(type(d) is int and 0<=d<=6 for d in settings['workdays']),'工作日配置无效')
            self.require(type(settings['reminder_minutes']) is int and settings['reminder_minutes']==15,'首版未确认提醒固定15分钟')
            self.require(type(settings['long_task_minutes']) is int and 1<=settings['long_task_minutes']<=1440,'时长阈值应为1到1440分钟')
            # Split active intervals before changing hours; historical durations retain their schedule.
            active=[dict(t) for t in db.execute("SELECT * FROM tasks WHERE status='active'")]
            for task in active:self.transition(db,task,'active',uid,'schedule_boundary')
            db.execute('UPDATE settings SET value=? WHERE id=1',(json.dumps(settings),))
            db.execute("UPDATE notification_delivery SET next_attempt=? WHERE status='pending' AND attempts=0",(self.clock(),))
            db.execute("UPDATE tasks SET active_schedule=? WHERE status='active'",(json.dumps(settings),))
            for n in db.execute('SELECT id,user_id,urgent FROM notifications WHERE available_at IS NULL').fetchall():
                if n['user_id'] in self.base.config['supervisor_ids']:continue
                due=self.clock() if n['urgent'] and in_work_hours(self.clock(),settings) else next_work(self.clock(),settings)
                db.execute('UPDATE notifications SET due_at=? WHERE id=?',(due,n['id']))
            for t in db.execute("SELECT id,urgent FROM tasks WHERE status='queued'").fetchall():
                eligible=self.clock() if t['urgent'] and in_work_hours(self.clock(),settings) else next_work(self.clock(),settings)
                db.execute('UPDATE tasks SET eligible_at=? WHERE id=?',(eligible,t['id']))
            self.event(db,None,uid,'settings',None,settings)
            for employee in self.base.config['employees']:self.promote(db,employee['id'])
            return settings
        if len(parts)==2 and parts[0]=='shops':
            self.require(boss,'只有老板可以调整店铺展示名',403)
            name=value.get('name','');self.require(isinstance(name,str) and 0<len(name.strip())<=100,'店铺名无效')
            self.require(db.execute('SELECT 1 FROM shops WHERE id=?',(parts[1],)).fetchone() is not None,'店铺不存在',404)
            db.execute('UPDATE shops SET name=? WHERE id=?',(name.strip(),parts[1]));self.event(db,None,uid,'shop_rename',None,{'shop_id':parts[1],'name':name.strip()})
            return {'message':'展示名已更新，店铺ID保持不变'}
        if path=='/push-subscriptions' and method=='POST':
            endpoint=value.get('endpoint','')
            from urllib.parse import urlsplit
            parsed=urlsplit(endpoint)
            self.require(parsed.scheme=='https' and parsed.hostname in ('fcm.googleapis.com','updates.push.services.mozilla.com','web.push.apple.com'),'不支持的推送服务地址')
            self.require(isinstance(value.get('keys'),dict) and set(value['keys'])=={'auth','p256dh'},'推送订阅格式无效')
            sid=hashlib.sha256(endpoint.encode()).hexdigest()
            db.execute('INSERT INTO push_subscriptions VALUES(?,?,?,?,1) ON CONFLICT(id) DO UPDATE SET user_id=excluded.user_id,subscription=excluded.subscription,enabled=1', (sid,uid,json.dumps(value),self.clock()))
            self.event(db,None,uid,'push_subscription',None,{'status':'registered'})
            return {'message':'订阅已保存；实际后台推送仍需HTTPS、服务器配置和设备验收','configured':bool(self.base.config.get('vapid_private_key'))}
        if path=='/notification-channel/resume' and method=='POST':
            self.require(boss,'只有老板可恢复通知渠道',403)
            self.require(value.get('verified') is True,'请先核实账号已解除限制且绑定正确')
            result=self.delivery.resume(db,value.get('user_id'))
            self.event(db,None,uid,'notification_resume',None,{'user_id':value.get('user_id')})
            return result
        if path=='/notification-channel/bind' and method=='POST':
            result=self.delivery.bind(db,uid,value)
            self.event(db,None,uid,'notification_bind',None,{'self':True})
            return result
        if path=='/engine/retry' and method=='POST':
            self.require(boss,'只有老板可以重新安排任务同步',403)
            db.execute("UPDATE engine_outbox SET next_attempt=? WHERE status!='done'",(self.clock(),))
            self.event(db,None,uid,'engine_retry',None,{'message':'重新安排待处理同步'})
            return {'message':'已重新安排同步，业务任务记录保持不变'}
        raise self.Error('业务接口不存在',404)

    def revision(self):
        """数据版本号：data_version 随其他连接提交递增；boot 标记保证进程重启后一定变化。"""
        if getattr(self,'_watch',None) is None:
            self._watch=sqlite3.connect(self.path,timeout=20,check_same_thread=False)
            self._watch.execute('PRAGMA busy_timeout=20000')
            self._boot=f'{time.time_ns():x}'
        try:
            version=self._watch.execute('PRAGMA data_version').fetchone()[0]
        except sqlite3.Error:
            version=-1
        try:
            stamp=Path(self.path).stat().st_mtime_ns
        except OSError:
            stamp=0
        return f'{self._boot}-{version}-{stamp}'

    def pulse(self,db,user,boss):
        """极轻量心跳：只回答“数据变没变”和“当前任务计时多少”，不返回业务数据。"""
        revision=self.revision()
        settings=self.settings(db)
        active=[]
        for r in db.execute("SELECT id,employee_id,elapsed_seconds,active_since,active_schedule FROM tasks WHERE status='active'").fetchall():
            if not boss and r['employee_id']!=user['id']:
                continue
            seconds=r['elapsed_seconds'] or 0
            if r['active_since']:
                schedule=json.loads(r['active_schedule'] or '{}') or settings
                seconds+=self.leave.working_seconds(db,r['employee_id'],r['active_since'],self.clock(),schedule)
            active.append({'id':r['id'],'processing_seconds':seconds})
        return {'revision':revision,'server_time':self.clock(),'active':active}

    def serialize_task(self,db,row,prefetch=None):
        t=dict(row);t['shop_ids']=json.loads(t['shop_ids'])
        bset=prefetch['settings'] if prefetch else self.settings(db)
        now=prefetch['now'] if prefetch else self.clock()
        if t['active_since'] is not None:
            t['processing_seconds']=t['elapsed_seconds']+self.leave.working_seconds(db,t['employee_id'],t['active_since'],now,json.loads(t['active_schedule']) or bset)
        else:
            t['processing_seconds']=t['elapsed_seconds']
        t['long_running']=t['status']=='active' and t['processing_seconds']>bset['long_task_minutes']*60
        if prefetch is not None:
            tid=t['id']
            t['last_finished_at']=prefetch['last_finished'].get(tid)
            t['engine_sync']='synced' if t['engine_id'] else 'pending'
            t['plan']=prefetch['plans'].get(tid)
            t['daily']=self.daily.get(db,tid) if tid in prefetch['daily_ids'] else None
            t['startup_owner']=prefetch['startup_owners'].get(tid)
            t['deadline_at']=prefetch['deadlines'].get(tid)
            t['product_execution']=prefetch['executions'].get(tid)
            t['dispatch_group']=prefetch['groups'].get(tid)
            return t
        t['last_finished_at']=db.execute("SELECT MAX(created) FROM events WHERE task_id=? AND action IN ('complete','approve')",(t['id'],)).fetchone()[0]
        t['engine_sync']='synced' if t['engine_id'] else 'pending'
        plan=db.execute('SELECT day,source_id,trigger,priority FROM task_plan_items WHERE task_id=?',(t['id'],)).fetchone()
        t['plan']=dict(plan) if plan else None
        t['daily']=self.daily.get(db,t['id'])
        t['startup_owner']=self.daily.owner(db,t['id'])
        deadline=db.execute('SELECT deadline_at FROM manual_task_deadlines WHERE task_id=? UNION ALL SELECT deadline_at FROM employee_applications WHERE task_id=? AND deadline_at IS NOT NULL LIMIT 1',(t['id'],t['id'])).fetchone();t['deadline_at']=deadline[0] if deadline else None
        execution=db.execute('SELECT id,kind,decision FROM product_exceptions WHERE execution_task=?',(t['id'],)).fetchone();t['product_execution']=dict(execution) if execution else None
        group=db.execute('SELECT group_id FROM dispatch_group_tasks WHERE task_id=?',(t['id'],)).fetchone();t['dispatch_group']=group[0] if group else None
        return t

    def _build_prefetch(self, db, now, bset_cache):
        deadlines={}
        for r in db.execute('SELECT task_id,deadline_at FROM employee_applications WHERE deadline_at IS NOT NULL'):
            deadlines.setdefault(r['task_id'],r['deadline_at'])
        for r in db.execute('SELECT task_id,deadline_at FROM manual_task_deadlines'):
            deadlines[r['task_id']]=r['deadline_at']
        return {
            'settings':bset_cache,
            'now':now,
            'last_finished':{r['task_id']:r['m'] for r in db.execute("SELECT task_id,MAX(created) AS m FROM events WHERE action IN ('complete','approve') GROUP BY task_id")},
            'plans':{r['task_id']:{'day':r['day'],'source_id':r['source_id'],'trigger':r['trigger'],'priority':r['priority']} for r in db.execute('SELECT task_id,day,source_id,trigger,priority FROM task_plan_items')},
            'daily_ids':{r[0] for r in db.execute('SELECT task_id FROM daily_work_tasks')},
            'startup_owners':{r['task_id']:{'shop_id':r['shop_id'],'day_number':r['day_number'],'source_id':r['source_id']} for r in db.execute('SELECT task_id,shop_id,day_number,source_id FROM startup_owner_tasks')},
            'deadlines':deadlines,
            'executions':{r['execution_task']:{'id':r['id'],'kind':r['kind'],'decision':r['decision']} for r in db.execute('SELECT execution_task,id,kind,decision FROM product_exceptions WHERE execution_task IS NOT NULL')},
            'groups':{r['task_id']:r['group_id'] for r in db.execute('SELECT task_id,group_id FROM dispatch_group_tasks')},
        }

    def list_tasks(self, db, user, boss, query=''):
        args=parse_qs(query or '')
        status=(args.get('status',['all'])[0] or 'all').strip()
        shop=(args.get('shop',[''])[0] or '').strip()
        q=(args.get('q',[''])[0] or '').strip()
        emp_raw=(args.get('employee',[''])[0] or '').strip()
        try:
            page=max(1,int(args.get('page',['1'])[0]))
            page_size=min(100,max(1,int(args.get('page_size',['24'])[0])))
        except ValueError:
            raise self.Error('分页参数无效',400)
        where=["status!='archived'"]
        params=[]
        if not boss:
            where.append('employee_id=?');params.append(user['id'])
        elif emp_raw:
            try:
                where.append('employee_id=?');params.append(int(emp_raw))
            except ValueError:
                raise self.Error('员工筛选参数无效',400)
        if status and status!='all':
            where.append('status=?');params.append(status)
        if shop:
            where.append('shop_ids LIKE ?');params.append('%"'+shop+'"%')
        if q:
            where.append('LOWER(title) LIKE ?');params.append('%'+q.lower()+'%')
        cond=' AND '.join(where)
        total=db.execute('SELECT COUNT(*) FROM tasks WHERE '+cond,params).fetchone()[0]
        order='ORDER BY urgent DESC,created DESC' if status!='submitted' else 'ORDER BY urgent DESC,created ASC'
        rows=db.execute(f'SELECT * FROM tasks WHERE {cond} {order} LIMIT ? OFFSET ?',params+[page_size,(page-1)*page_size]).fetchall()
        now=self.clock();bset=self.settings(db)
        prefetch=self._build_prefetch(db,now,bset)
        items=[self.serialize_task(db,r,prefetch=prefetch) for r in rows]
        return {'items':items,'total':total,'page':page,'page_size':page_size,'has_more':page*page_size<total}

    def bootstrap(self, db, user, boss):
        channel,channel_error=self.delivery.config()
        uid=user['id'];params=() if boss else (uid,)
        now=self.clock();bset_cache=self.settings(db)
        # 历史终态任务拆出分页：bootstrap 仅返回进行中/待处理任务 + 近 3 天终态任务，大幅降低首屏体积与冷查询耗时
        history_cutoff=now-3*86400
        emp_cond='' if boss else ' AND employee_id=?'
        task_counts={'all':0}
        for r in db.execute("SELECT status,COUNT(*) AS c FROM tasks WHERE status!='archived'"+emp_cond+' GROUP BY status',params):
            task_counts[r['status']]=r['c'];task_counts['all']+=r['c']
        task_rows=db.execute(
            "SELECT * FROM tasks WHERE status!='archived'"+emp_cond+
            " AND (status NOT IN ('completed','cancelled','retired','withdrawn','covered') OR created>=?) ORDER BY urgent DESC,created",
            params+(history_cutoff,)
        ).fetchall()
        prefetch=self._build_prefetch(db,now,bset_cache)
        tasks=[self.serialize_task(db,r,prefetch=prefetch) for r in task_rows]
        req_scope='' if boss else ' AND ((employee_id=? AND task_id NOT IN (SELECT task_id FROM aftersale_cases) AND task_id NOT IN (SELECT task_id FROM task_issue_links)) OR task_id IN (SELECT task_id FROM aftersale_cases WHERE owner_id=?) OR task_id IN (SELECT l.task_id FROM task_issue_links l JOIN tasks t ON t.id=l.task_id WHERE t.employee_id=?))'
        req_args=() if boss else (uid,uid,uid)
        requests=[dict(r) for r in db.execute("SELECT * FROM requests WHERE task_id IN (SELECT id FROM tasks WHERE status!='archived')"+req_scope+" AND (status='pending' OR created>=?) ORDER BY urgent DESC,CASE kind WHEN 'aftersale' THEN 0 WHEN 'help' THEN 1 WHEN 'approval' THEN 2 ELSE 3 END,created",req_args+(history_cutoff,))]
        for r in requests:r['detail']=json.loads(r['detail'])
        notice_scope='' if boss else ' AND (task_id IS NULL OR task_id IN (SELECT id FROM tasks WHERE employee_id=?))'
        notices=[dict(r) for r in db.execute("SELECT * FROM notifications WHERE user_id=? AND id NOT IN (SELECT notification_id FROM notification_handoffs) AND id NOT IN (SELECT notification_id FROM notification_retractions) AND (task_id IS NULL OR task_id IN (SELECT id FROM tasks WHERE status!='archived')) AND (due_at<=? OR available_at IS NOT NULL)"+notice_scope+' AND (confirmed_at IS NULL OR created>=?) ORDER BY confirmed_at IS NULL DESC,created DESC LIMIT 120',(uid,now)+(() if boss else (uid,))+(now-14*86400,))]
        tracking=[dict(r) for r in db.execute("SELECT n.*,t.title AS task_title FROM notifications n LEFT JOIN tasks t ON t.id=n.task_id WHERE n.kind IN ('dispatch','reply','reminder') AND (n.task_id IS NULL OR t.status!='archived') ORDER BY n.created DESC LIMIT 100")] if boss else []
        from notification_provider import LABELS
        deliveries={r['notification_id']:r for r in db.execute('SELECT notification_id,status,attempted_at FROM notification_delivery')}
        handoffs={r[0] for r in db.execute('SELECT notification_id FROM notification_handoffs')} if tracking else set()
        for n in notices+tracking:
            delivery=deliveries.get(n['id'])
            n['wechat_label']=LABELS[delivery['status']] if delivery else ('本次不发送微信或为启用前历史消息' if channel.get('enabled') else '渠道未启用')
            if delivery:n['attempted_at']=delivery['attempted_at']
        for n in tracking:
            n['superseded']=n['id'] in handoffs
            n['phase']='已随案件交接' if n['superseded'] else '员工已确认' if n['confirmed_at'] is not None else '站内可见，待确认' if n['available_at'] is not None else '已安排，待工作时段'
        bset=self.settings(db)
        try:
            me_off=self.leave.is_off(db,uid,datetime.fromtimestamp(self.clock(),TZ).date().isoformat())
            me_next=self.leave.next_work(db,uid,self.clock(),bset)
        except Exception:
            me_off,me_next=False,None
        shop_sql,shop_args=self.business.access_filter(uid,boss) if self.base.config.get('business_enabled') else ('',())
        shop_query='SELECT s.* FROM shops s JOIN shop_profiles p ON p.shop_id=s.id'+shop_sql+' ORDER BY s.alias'
        return {'revision':self.revision(),'me':{'id':uid,'username':user['username'],'boss':boss,'today_off':me_off,'next_work_start':me_next},'shops':[dict(s) for s in db.execute(shop_query,shop_args)],
                'employees':self.base.config['employees'] if boss else [],'tasks':tasks,'task_counts':task_counts,'requests':requests,'applications':self.applications.get(db,user,boss)['applications'],'notifications':notices,'tracking':tracking,
                'settings':bset,'daily_settings':self.daily.settings(db),'migration_enabled':bool(boss and self.base.config.get('v4_migration_enabled')),'leave':self.leave.route_get(db,user,boss,'/leave'),'server_time':self.clock(),'source':self.base.config.get('data_source','隔离模拟试点'),
                'business_enabled':bool(self.base.config.get('business_enabled')),'business':self.business.bootstrap(db,uid,boss) if self.base.config.get('business_enabled') else None,
                'notification_channel':{'enabled':channel.get('enabled',False),'mode':channel.get('mode','dry_run')},
                'clock_mode':'模拟业务时钟' if self.base.config.get('demo_clock') else '服务器北京时间',
                'push':{'configured':bool(self.base.config.get('vapid_private_key') and self.base.config.get('vapid_public_key')),'public_key':self.base.config.get('vapid_public_key'),'device_acceptance':'未完成真实手机HTTPS后台接收验收'},
                'engine_jobs':[dict(r) for r in db.execute("SELECT id,task_id,action,status,attempts,last_error FROM engine_outbox WHERE status!='done'")] if boss else []}

    def reports(self,db,user,boss,days):
        self.require(days in (1,7,14,30),'统计区间只支持今天、7、14、30天')
        end=datetime.fromtimestamp(self.clock(),TZ).date();start=end-timedelta(days=days-1)
        task_rows=db.execute("SELECT * FROM tasks WHERE status!='archived'"+('' if boss else ' AND employee_id=?'),() if boss else (user['id'],)).fetchall()
        ids={r['id'] for r in task_rows};owners={r['id']:r['employee_id'] for r in task_rows};rows={str(start+timedelta(days=i)):{'date':str(start+timedelta(days=i)),'submitted':0,'approved':0,'paused':0,'problems':0,'processing_seconds':0,'confirmed':0} for i in range(days)}
        distinct=set()
        start_ts=datetime.combine(start,dtime(),TZ).timestamp()
        bset=self.settings(db)
        for e in db.execute('SELECT * FROM events WHERE created>=? ORDER BY created',(start_ts,)):
            if e['task_id'] not in ids:continue
            day=str(datetime.fromtimestamp(e['created'],TZ).date())
            key={'complete':'submitted','approve':'approved','pause':'paused','problem':'problems','ack':'confirmed'}.get(e['action'])
            unique=(day,key,e['task_id'])
            if day in rows and key and (key not in ('submitted','approved') or unique not in distinct):rows[day][key]+=1;distinct.add(unique)
        spans=[dict(s) for s in db.execute('SELECT * FROM work_spans WHERE stop>=?',(start_ts,)) if s['task_id'] in ids]
        spans.extend({'task_id':r['id'],'start':r['active_since'],'stop':self.clock(),'schedule':r['active_schedule'],'employee_id':r['employee_id']} for r in task_rows if r['active_since'] is not None)
        for s in spans:
            for day,row in rows.items():
                a=datetime.combine(datetime.fromisoformat(day).date(),dtime(),TZ).timestamp();b=a+86400
                if s['stop']<=a or s['start']>=b:continue
                row['processing_seconds']+=self.leave.working_seconds(db,s['employee_id'] if s['employee_id'] is not None else owners[s['task_id']],max(a,s['start']),min(b,s['stop']),json.loads(s['schedule']) or bset)
        averages=[]
        for n in db.execute('SELECT task_id,user_id,available_at,confirmed_at FROM notifications WHERE confirmed_at>=? AND available_at IS NOT NULL',(start_ts,)):
            if n['task_id'] in ids and str(datetime.fromtimestamp(n['confirmed_at'],TZ).date()) in rows:
                averages.append(self.leave.working_seconds(db,n['user_id'],n['available_at'],n['confirmed_at'],self.settings(db)))
        return {'business_daily':self.business.trends(db,user['id'],boss,days) if self.base.config.get('business_enabled') else None,'days':days,'daily':list(rows.values()),'ack_average_seconds':int(sum(averages)/len(averages)) if averages else None,
                'timeline':[dict(e) for e in db.execute('SELECT * FROM events ORDER BY created DESC LIMIT 500') if e['task_id'] in ids and str(datetime.fromtimestamp(e['created'],TZ).date()) in rows],
                'note':'工作台分配与事件记录；不是第三方软件点击监控，任务数量不等于店铺经营成果。未记录的实际劳动时长未知。'}

    def route(self,user,boss,method,fullpath,body,key='',query=''):
        self.require(boss or user['id'] in [e['id'] for e in self.base.config['employees']], '账号未加入试点员工名单',403)
        path=fullpath[len('/api/v1/ops'):]
        with self.db() as db:
            if method=='GET':
                if path=='/pulse':return self.pulse(db,user,boss)
                if path=='/selection':return self.selection.get(db,user,boss)
                if path=='/applications':return self.applications.get(db,user,boss)
                if path=='/quality':
                    args=parse_qs(query)
                    try:days=int(args.get('days',['7'])[0]);employee=int(args['employee'][0]) if args.get('employee') else None
                    except ValueError:raise self.Error('统计筛选条件无效',400)
                    return self.quality.report(db,user,boss,days,employee,args.get('shop',[None])[0])
                app_parts=path.strip('/').split('/')
                if len(app_parts)==4 and app_parts[0]=='applications' and app_parts[2]=='images':return self.applications.image(db,user,boss,app_parts[1],app_parts[3])
                if path=='/v4/migration/preview':return self.migration.plan(db,user,boss)
                if path=='/leave':return self.leave.route_get(db,user,boss,path)
                if path.startswith('/business'):return self.business.route_get(db,user,boss,path,query)
                if path=='/bootstrap':return self.bootstrap(db,user,boss)
                if path=='/tasks':return self.list_tasks(db,user,boss,query)
                if path=='/notification-channel':return self.delivery.summary(db,user['id'],boss)
                if path=='/reports':return self.reports(db,user,boss,int(parse_qs(query).get('days',['7'])[0]))
                parts=path.strip('/').split('/')
                if len(parts)==3 and parts[0]=='tasks' and parts[2]=='discussion':
                    self.task(db,parts[1],user['id'],boss)
                    result=[]
                    for row in db.execute('SELECT * FROM task_discussions WHERE task_id=? ORDER BY created,id',(parts[1],)):
                        item=dict(row);item['actor_role']='老板' if row['actor_id'] in self.base.config['supervisor_ids'] else '员工';item['images']=[{'id':r['id'],'mime':r['mime']} for r in db.execute('SELECT id,mime FROM discussion_images WHERE discussion_id=? ORDER BY id',(row['id'],))];result.append(item)
                    return {'messages':result}
                if len(parts)==4 and parts[0]=='tasks' and parts[2]=='discussion-image':
                    source=db.execute('SELECT employee_id,status FROM tasks WHERE id=?',(parts[1],)).fetchone()
                    allowed=source is not None and source['status']!='archived' and (boss or source['employee_id']==user['id'])
                    if not allowed and source is not None and source['status']!='archived':
                        details=db.execute('SELECT r.detail FROM requests r JOIN task_issue_links l ON l.task_id=r.task_id JOIN tasks t ON t.id=l.task_id WHERE l.source_task_id=? AND t.employee_id=?',(parts[1],user['id'])).fetchall()
                        allowed=any(parts[3] in json.loads(row['detail']).get('evidence_ids',[]) for row in details)
                    self.require(allowed,'无权访问该图片',403)
                    row=db.execute('SELECT i.mime,i.data FROM discussion_images i JOIN task_discussions d ON d.id=i.discussion_id WHERE i.id=? AND d.task_id=?',(parts[3],parts[1])).fetchone()
                    self.require(row is not None,'图片不存在',404)
                    return {'mime':row['mime'],'base64':base64.b64encode(row['data']).decode('ascii')}
                if len(parts)==2 and parts[0]=='tasks':
                    t=self.task(db,parts[1],user['id'],boss)
                    return {'task':self.serialize_task(db,t),'events':[dict(e) for e in db.execute('SELECT * FROM events WHERE task_id=? ORDER BY id',(t['id'],))]}
                if len(parts)==2 and parts[0]=='requests':
                    r=db.execute('SELECT * FROM requests WHERE id=?',(parts[1],)).fetchone();self.require(r is not None,'事项不存在',404);r=dict(r)
                    case=db.execute('SELECT owner_id FROM aftersale_cases WHERE task_id=?',(r['task_id'],)).fetchone()
                    issue=db.execute('SELECT t.employee_id FROM task_issue_links l JOIN tasks t ON t.id=l.task_id WHERE l.task_id=?',(r['task_id'],)).fetchone()
                    owner=case['owner_id'] if case is not None else issue['employee_id'] if issue is not None else r['employee_id']
                    self.require(boss or owner==user['id'],'无权访问',403);r['detail']=json.loads(r['detail'])
                    r['history']=[dict(e) for e in db.execute('SELECT * FROM events WHERE task_id=? ORDER BY id',(r['task_id'],))]
                    r['reply_evidence_ids']=[x['image_id'] for x in db.execute('SELECT image_id FROM request_reply_images WHERE request_id=?',(r['id'],))]
                    if r['kind']=='approval':
                        sku=r['detail'].get('sku');r['product_history']=[]
                        current_task=self.task(db,r['task_id'],user['id'],boss)
                        for past in db.execute("SELECT r.* FROM requests r JOIN tasks t ON t.id=r.task_id WHERE r.kind='approval' AND r.id!=? AND t.shop_ids=? ORDER BY r.created DESC",(r['id'],current_task['shop_ids'])):
                            p=dict(past)
                            if json.loads(p['detail']).get('sku')==sku and (boss or p['employee_id']==user['id']):r['product_history'].append(p)
                    if boss:
                        token=secrets.token_urlsafe(24)
                        db.execute('INSERT INTO review_views VALUES(?,?,?,?) ON CONFLICT(request_id,user_id) DO UPDATE SET token=excluded.token,viewed_at=excluded.viewed_at',(r['id'],user['id'],token,self.clock()));r['view_token']=token
                    return r
                raise self.Error('业务接口不存在',404)
            self.require(method=='POST','不支持的业务方法',405)
            self.require(isinstance(key,str) and 8<=len(key)<=150,'写入请求必须提供幂等编号',400)
            value=json.loads(body or b'{}');self.require(isinstance(value,dict),'请求体应为对象')
            digest=hashlib.sha256((method+path+json.dumps(value,sort_keys=True,ensure_ascii=False)).encode()).hexdigest()
            db.execute('BEGIN IMMEDIATE')
            old=db.execute('SELECT * FROM idempotency WHERE user_id=? AND key=?',(user['id'],key)).fetchone()
            if old:
                self.require(old['digest']==digest,'同一请求编号不能用于不同内容',409)
                return json.loads(old['response'])
            result=self.mutate(db,user,boss,method,path,value)
            db.execute('INSERT INTO idempotency VALUES(?,?,?,?,?)',(user['id'],key,digest,json.dumps(result,ensure_ascii=False),self.clock()))
            return result

    def guard_engine_edit(self,engine_id,user):
        with self.db() as db:
            row=db.execute('SELECT employee_id,status FROM tasks WHERE engine_id=?',(engine_id,)).fetchone()
            if row:self.require(row['employee_id']==user['id'] and row['status'] in ('active','paused'),'任务已提交或等待老板，不能修改证据',403)

    def guard_engine_read(self,engine_id,user):
        with self.db() as db:
            row=db.execute('SELECT employee_id FROM tasks WHERE engine_id=?',(engine_id,)).fetchone()
            self.require(row is not None and row['employee_id']==user['id'],'无权读取非本人任务或证明',403)

    def engine(self,method,path,value=None):
        auth=json.loads(Path(self.base.config['engine_auth_file']).read_text())
        return self.base.request_json({'Authorization':'Bearer '+auth['token']},method,path,value)

    def sync_job(self,job):
        with self.db() as db:task=dict(db.execute('SELECT * FROM tasks WHERE id=?',(job['task_id'],)).fetchone())
        if task['status']=='cancelled':
            if task['engine_id']:
                value=self.engine('GET',f'/tasks/{task["engine_id"]}')
                changed=not value.get('title','').startswith('[已取消] ') or not value.get('done')
                if not value.get('title','').startswith('[已取消] '):value['title']='[已取消] '+value.get('title','')
                if changed:value['done']=True;self.engine('POST',f'/tasks/{task["engine_id"]}',value)
            return
        if not task['engine_id']:
            marker='OPS:'+task['id'];found=self.engine('GET','/tasks?'+urlencode({'s':marker})) or []
            matches=[r for r in found if marker in r['title'] and r['project_id']==self.base.config['engine_project_id']]
            if matches:engine=matches[0]
            else:engine=self.engine('PUT',f'/projects/{self.base.config["engine_project_id"]}/tasks',{'title':task['title']+' ['+marker+']','description':task['instructions']+'\n数据来源：'+task['source'],'priority':5 if task['urgent'] else 3})
            if task['employee_id'] not in [a['id'] for a in engine.get('assignees') or []]:
                self.engine('PUT',f'/tasks/{engine["id"]}/assignees',{'user_id':task['employee_id']})
            with self.db() as db:db.execute('UPDATE tasks SET engine_id=? WHERE id=?',(engine['id'],task['id']))
            task['engine_id']=engine['id']
        if job['action']=='assign':
            value=self.engine('GET',f'/tasks/{task["engine_id"]}')
            if task['employee_id'] not in [a['id'] for a in value.get('assignees') or []]:self.engine('PUT',f'/tasks/{task["engine_id"]}/assignees',{'user_id':task['employee_id']})
            with self.db() as db:
                previous=set()
                for row in db.execute("SELECT detail FROM events WHERE task_id=? AND action IN ('dispatch_reassigned','shop_handoff','aftersale_coverage_handoff','issue_coverage_handoff')",(task['id'],)):
                    old=json.loads(row['detail']).get('previous_employee_id')
                    if type(old) is int and old!=task['employee_id']:previous.add(old)
            for old in previous.intersection({a['id'] for a in value.get('assignees') or []}):self.engine('DELETE',f'/tasks/{task["engine_id"]}/assignees/{old}')
        if job['action']=='update':
            value=self.engine('GET',f'/tasks/{task["engine_id"]}');value['priority']=5 if task['urgent'] else 3;self.engine('POST',f'/tasks/{task["engine_id"]}',value)
        if job['action']=='complete':
            value=self.engine('GET',f'/tasks/{task["engine_id"]}')
            if not value['done']:
                value['done']=True;self.engine('POST',f'/tasks/{task["engine_id"]}',value)

    def tick(self, include_engine=True):
        with self.lock:
            now=self.clock()
            with self.db() as db:
                settings=self.settings(db)
                db.execute('UPDATE notifications SET available_at=? WHERE available_at IS NULL AND due_at<=?',(now,now))
                notices=db.execute("SELECT * FROM notifications WHERE confirmed_at IS NULL AND available_at IS NOT NULL AND reminder_sent_at IS NULL AND kind IN ('dispatch','reply') AND (task_id IS NULL OR task_id IN (SELECT id FROM tasks WHERE status NOT IN ('retired','archived')))").fetchall()
                channel,_=self.delivery.config()
                for n in notices:
                    if db.execute('SELECT 1 FROM notification_handoffs WHERE notification_id=?',(n['id'],)).fetchone():continue
                    if db.execute('SELECT 1 FROM notification_retractions WHERE notification_id=?',(n['id'],)).fetchone():continue
                    if n['task_id'] and n['user_id'] not in self.base.config['supervisor_ids']:
                        case=db.execute('SELECT owner_id FROM aftersale_cases WHERE task_id=?',(n['task_id'],)).fetchone()
                        if case is not None and case['owner_id']!=n['user_id']:continue
                    if channel.get('mode')=='live' and n['created'] < channel.get('live_since',0):continue
                    if n['user_id'] in self.base.config['supervisor_ids']:continue
                    if self.leave.next_work(db,n['user_id'],now,settings)>now or self.leave.working_seconds(db,n['user_id'],n['available_at'],now,settings)<settings['reminder_minutes']*60:continue
                    self.notify(db,n['user_id'],'请确认收到：'+n['title'],n['body'],'reminder','reminder:'+n['id'],n['task_id'],n['request_id'])
                    db.execute('UPDATE notifications SET reminder_sent_at=? WHERE id=?',(now,n['id']))
                    task=db.execute('SELECT * FROM tasks WHERE id=?',(n['task_id'],)).fetchone()
                    self.event(db,dict(task) if task else None,0,'reminder',task['status'] if task else None,{'notification_id':n['id']})
                self.leave.tick(db)
                warning_minutes=self.business.settings(db)['deadline_warning_minutes']
                for task in db.execute("SELECT d.task_id,d.deadline_at FROM manual_task_deadlines d JOIN tasks t ON t.id=d.task_id WHERE d.deadline_at<=? AND t.status NOT IN ('submitted','completed','cancelled','archived','retired','covered','withdrawn')",(now+warning_minutes*60,)).fetchall():
                    for boss in self.base.config['supervisor_ids']:
                        self.notify(db,boss,'临时任务临近截止时间','请在工作台核对任务进度并安排处理。','request',f'manual-deadline:{task["task_id"]}:{task["deadline_at"]}:{boss}',task['task_id'],urgent=True)
                for issue in db.execute("SELECT d.task_id,d.deadline_at,t.title FROM issue_deadlines d JOIN tasks t ON t.id=d.task_id WHERE d.alerted=0 AND d.deadline_at<=? AND t.status NOT IN ('completed','archived','retired','covered','withdrawn')",(now+warning_minutes*60,)).fetchall():
                    for boss in self.base.config['supervisor_ids']:
                        self.notify(db,boss,'平台异常临近实际截止时间','请打开工作台核对异常、责任店铺和平台时限，及时安排处理。','request',f'issue-deadline:{issue["task_id"]}:{boss}',issue['task_id'],urgent=True)
                    db.execute('UPDATE issue_deadlines SET alerted=1 WHERE task_id=?',(issue['task_id'],))
                self.plan.activate(db)
                self.daily.generate(db)
                self.daily.remind_afternoon(db)
                self.applications.tick(db)
                self.business.tick(db)
                self.selection.tick(db)
                for employee in self.base.config['employees']:self.promote(db,employee['id'])
                self.delivery.enqueue(db)
        # 网络 IO 移出全局请求锁：引擎或推送服务变慢时，不能把所有工作台请求堵在后面。
        channel, _ = self.delivery.config()
        if not channel.get('enabled'):self.deliver_push()
        if include_engine:
            with self.db() as db:jobs=[dict(r) for r in db.execute("SELECT * FROM engine_outbox WHERE status!='done' AND next_attempt<=? ORDER BY id LIMIT 5",(now,))]
            for job in jobs:
                try:
                    self.sync_job(job)
                    with self.db() as db:db.execute("UPDATE engine_outbox SET status='done',last_error=NULL WHERE id=?",(job['id'],))
                except Exception as error:
                    message='官方API '+str(getattr(error,'status','连接异常'))+'：'+getattr(error,'message',type(error).__name__)
                    with self.db() as db:db.execute("UPDATE engine_outbox SET status='retry',attempts=attempts+1,next_attempt=?,last_error=? WHERE id=?",(now+min(300,2**min(job['attempts']+1,8)),message,job['id']))

    def deliver_push(self):
        # Real Web Push remains opt-in; station messages never claim successful phone delivery.
        if not self.base.config.get('vapid_private_key'):return
        try:
            from pywebpush import webpush
        except ImportError:
            with self.db() as db:db.execute("UPDATE notifications SET push_status='sender_unavailable' WHERE available_at IS NOT NULL AND confirmed_at IS NULL AND kind!='request'")
            return
        with self.db() as db:
            pending=[dict(r) for r in db.execute("SELECT * FROM notifications WHERE available_at IS NOT NULL AND confirmed_at IS NULL AND attempts<3 AND push_status NOT IN ('accepted','expired') AND user_id NOT IN ("+','.join('?' for _ in self.base.config['supervisor_ids'])+")",self.base.config['supervisor_ids'])]
        for n in pending:
            with self.db() as db:settings=self.settings(db)
            if next_work(self.clock(),settings)>self.clock():continue
            if self.clock()<n['due_at']+n['attempts']*60:continue
            with self.db() as db:subs=[dict(r) for r in db.execute('SELECT * FROM push_subscriptions WHERE user_id=? AND enabled=1',(n['user_id'],))]
            if not subs:continue
            accepted=False
            for sub in subs:
                try:
                    webpush(subscription_info=json.loads(sub['subscription']),data=json.dumps({'title':n['title'],'body':n['body'],'id':n['id'],'url':'/workbench'},ensure_ascii=False),vapid_private_key=self.base.config['vapid_private_key'],vapid_claims={'sub':self.base.config['vapid_contact']},timeout=10)
                    accepted=True
                except Exception as error:
                    if getattr(getattr(error,'response',None),'status_code',None) in (404,410):
                        with self.db() as db:db.execute('UPDATE push_subscriptions SET enabled=0 WHERE id=?',(sub['id'],))
            with self.db() as db:db.execute('UPDATE notifications SET attempted_at=?,attempts=attempts+1,push_status=? WHERE id=?',(self.clock(),'accepted' if accepted else 'failed',n['id']))

    def run(self):
        while True:
            try:self.tick()
            except Exception as error:print('operations worker:',type(error).__name__,flush=True)
            time.sleep(2)
