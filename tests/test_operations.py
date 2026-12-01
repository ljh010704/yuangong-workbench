import concurrent.futures
from datetime import datetime
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import threading
import unittest
import uuid
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'app'))
from operations import Operations, TZ, work_seconds, next_work

class Error(Exception):
    def __init__(self,message,status=403):self.message=message;self.status=status;super().__init__(message)
class Clock:
    def __init__(self):self.value=datetime(2026,10,28,9,tzinfo=TZ).timestamp()
    def __call__(self):return self.value
    def advance(self,n):self.value+=n
    def set(self,text):self.value=datetime.fromisoformat(text).replace(tzinfo=TZ).timestamp()
class Base:
    def __init__(self,path):self.config={'operations_db':str(path),'supervisor_ids':[1],'employees':[{'id':2,'username':'employee'}]}
class WorkflowTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.clock=Clock();self.lock=threading.RLock();self.base=Base(Path(self.tmp.name)/'ops.db');self.ops=Operations(self.base,Error,self.lock,self.clock)
        self.boss={'id':1,'username':'boss'};self.employee={'id':2,'username':'employee'};self.other={'id':3,'username':'other'}
        with self.ops.db() as db:self.shops=[r['id'] for r in db.execute('SELECT id FROM shops ORDER BY alias')]
    def tearDown(self):self.tmp.cleanup()
    def call(self,path,value=None,user=None,boss=False,key=None,method=None):
        user=user or (self.boss if boss else self.employee)
        with self.lock:return self.ops.route(user,boss,method or ('POST' if value is not None else 'GET'),'/api/v1/ops'+path,b'' if value is None else json.dumps(value).encode(),key or str(uuid.uuid4()))
    def create(self,title='日常任务',urgent=False,key=None):return self.call('/tasks',{'title':title,'instructions':'核查订单并保存证据','employee_id':2,'shop_ids':self.shops,'urgent':urgent},boss=True,key=key)['id']
    def bootstrap(self,boss=False):return self.call('/bootstrap',boss=boss)
    def task(self,tid):return next(t for t in self.bootstrap()['tasks'] if t['id']==tid)
    def request(self,kind='help'):
        tid=self.create();detail={'description':'需要帮助'}
        if kind=='approval':detail={'product_name':'坚果组合','sku':'SKU-001','employee_advice':'请核价','costs':{'sale_price':'19.80','purchase_cost':'12.40','platform_fee':'0.80','fulfillment_cost':'2.40','advertising_cost':None}}
        self.call('/tasks/'+tid+'/problem',{'kind':kind,'summary':'请老板处理','detail':detail})
        return tid,next(r for r in self.bootstrap(True)['requests'] if r['task_id']==tid)
    def assertDenied(self,fn,status):
        with self.assertRaises(Error) as e:fn()
        self.assertEqual(status,e.exception.status)
    def test_fixed_shop_ids_and_rename(self):
        s=self.bootstrap(True)['shops'][0];self.call('/shops/'+s['id'],{'name':'更名但保留身份'},boss=True)
        self.assertEqual(self.bootstrap(True)['shops'][0]['id'],s['id'])
        self.assertDenied(lambda:self.call('/shops/'+s['id'],{'name':'越权'}),403)
    def test_only_one_current_task(self):
        a=self.create('第一项');b=self.create('第二项')
        self.assertEqual(self.task(a)['status'],'active');self.assertEqual(self.task(b)['status'],'queued')
        self.call('/tasks/'+a+'/complete',{})
        self.assertEqual(self.task(a)['status'],'submitted');self.assertEqual(self.task(b)['status'],'active')
    def test_pause_preserves_reason_progress_and_excludes_duration(self):
        a=self.create();self.clock.advance(600);self.call('/tasks/'+a+'/pause',{'reason':'缺货','progress':'已核查8条'})
        self.clock.advance(3600);self.call('/tasks/'+a+'/resume',{});self.clock.advance(60)
        t=self.task(a);self.assertEqual(t['processing_seconds'],660);self.assertEqual(t['progress'],'已核查8条');self.assertEqual(t['pause_reason'],'缺货')
    def test_pause_requires_known_progress(self):
        a=self.create();self.assertDenied(lambda:self.call('/tasks/'+a+'/pause',{'reason':'缺货','progress':''}),400)
        self.assertEqual(self.task(a)['status'],'active')
    def test_urgent_interruption_returns_original(self):
        a=self.create('上架');self.clock.advance(180);u=self.create('紧急售后',True)
        self.assertEqual(self.task(a)['status'],'interrupted');self.assertEqual(self.task(u)['status'],'active')
        self.clock.advance(120);self.call('/tasks/'+u+'/complete',{})
        self.assertEqual(self.task(a)['status'],'active');self.assertEqual(self.task(a)['elapsed_seconds'],180)
    def test_nested_interruptions(self):
        a=self.create();b=self.create('紧急1',True);c=self.create('紧急2',True)
        self.call('/tasks/'+c+'/complete',{});self.assertEqual(self.task(b)['status'],'active')
        self.call('/tasks/'+b+'/complete',{});self.assertEqual(self.task(a)['status'],'active')
    def test_idempotent_dispatch_and_conflict(self):
        key=str(uuid.uuid4());a=self.create(key=key);b=self.create(key=key);self.assertEqual(a,b)
        self.assertEqual(len(self.bootstrap()['tasks']),1)
        self.assertDenied(lambda:self.create('不同内容',key=key),409)
    def test_concurrent_complete_once(self):
        a=self.create();key=str(uuid.uuid4())
        with concurrent.futures.ThreadPoolExecutor(4) as pool:
            result=list(pool.map(lambda _:self.call('/tasks/'+a+'/complete',{},key=key),range(4)))
        self.assertEqual(len(result),4)
        with self.ops.db() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM events WHERE action='complete'").fetchone()[0],1)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM requests').fetchone()[0],1)
    def test_other_employee_cannot_read_or_act(self):
        a=self.create();self.assertDenied(lambda:self.call('/tasks/'+a,user=self.other),403)
        self.assertDenied(lambda:self.call('/tasks/'+a+'/complete',{},user=self.other),403)
        self.assertDenied(lambda:self.call('/bootstrap',user=self.other),403)
    def test_employee_cannot_dispatch_or_approve(self):
        self.assertDenied(lambda:self.call('/tasks',{'title':'越权'}),403)
        tid,r=self.request();self.assertDenied(lambda:self.call('/requests/'+r['id']+'/reply',{'decision':'reply','note':'冒充老板'}),403)
    def test_completion_requires_boss(self):
        a=self.create();self.call('/tasks/'+a+'/complete',{})
        r=self.bootstrap(True)['requests'][0]
        self.assertEqual(self.task(a)['status'],'submitted')
        self.call('/requests/'+r['id']+'/reply',{'decision':'approve','note':'确认通过'},boss=True)
        self.assertEqual(self.task(a)['status'],'completed')
    def test_product_details_required_before_approval(self):
        a,r=self.request('approval')
        self.assertDenied(lambda:self.call('/requests/'+r['id']+'/reply',{'decision':'approve','note':'同意'},boss=True),403)
        full=self.call('/requests/'+r['id'],boss=True)
        self.assertIsNone(full['detail']['costs']['advertising_cost'])
        self.assertIn('未核实',full['detail']['source'])
        self.call('/requests/'+r['id']+'/reply',{'decision':'approve','note':'先核查广告分摊','view_token':full['view_token']},boss=True)
        self.assertEqual(self.task(a)['status'],'awaiting_ack')
    def test_invalid_product_does_not_mutate_task(self):
        a=self.create()
        self.assertDenied(lambda:self.call('/tasks/'+a+'/problem',{'kind':'approval','summary':'审批','detail':{'product_name':'x','sku':'a','employee_advice':'测试','costs':{'sale_price':'NaN','purchase_cost':None,'platform_fee':None,'fulfillment_cost':None,'advertising_cost':None}}}),400)
        self.assertEqual(self.task(a)['status'],'active')
    def test_every_reply_creates_notification_and_ack(self):
        a,r=self.request();self.clock.advance(1200)
        self.call('/requests/'+r['id']+'/reply',{'decision':'reply','note':'货源已确认，继续处理'},boss=True);self.ops.tick(False)
        notice=next(n for n in self.bootstrap()['notifications'] if n['kind']=='reply')
        self.assertEqual(self.task(a)['status'],'awaiting_ack')
        self.call('/notifications/'+notice['id']+'/ack',{})
        self.assertEqual(self.task(a)['status'],'active')
        self.assertEqual(self.task(a)['processing_seconds'],0)
        before=len(self.call('/tasks/'+a)['events']);self.call('/notifications/'+notice['id']+'/ack',{})
        self.assertEqual(len(self.call('/tasks/'+a)['events']),before)
    def test_after_hours_next_work_start(self):
        self.clock.set('2026-10-28T17:30:00');a=self.create();self.ops.tick(False)
        self.assertEqual(self.task(a)['status'],'queued');self.assertEqual(self.bootstrap()['notifications'],[])
        self.clock.set('2026-10-29T09:00:00');self.ops.tick(False)
        self.assertEqual(self.task(a)['status'],'active');self.assertTrue(self.bootstrap()['notifications'])
    def test_workdays_configuration_skips_weekend(self):
        self.call('/settings',{'workdays':[0,1,2,3,4]},boss=True)
        self.clock.set('2026-10-30T18:00:00');a=self.create()
        due=self.task(a)['eligible_at'];self.assertEqual(datetime.fromtimestamp(due,TZ).isoformat(),'2026-11-02T09:00:00+08:00')
    def test_remind_only_once_after_15_working_minutes(self):
        a=self.create();self.ops.tick(False);self.clock.advance(899);self.ops.tick(False)
        self.assertEqual(sum(n['kind']=='reminder' for n in self.bootstrap()['notifications']),0)
        self.clock.advance(1);self.ops.tick(False);self.clock.advance(1);self.ops.tick(False);self.ops.tick(False)
        self.assertEqual(sum(n['kind']=='reminder' for n in self.bootstrap()['notifications']),1)
    def test_reminder_does_not_count_off_hours(self):
        self.clock.set('2026-10-28T16:55:00');self.create();self.ops.tick(False)
        self.clock.set('2026-10-29T09:09:00');self.ops.tick(False)
        self.assertEqual(sum(n['kind']=='reminder' for n in self.bootstrap()['notifications']),0)
        self.clock.advance(60);self.ops.tick(False)
        self.assertEqual(sum(n['kind']=='reminder' for n in self.bootstrap()['notifications']),1)
    def test_urgent_after_hours_is_explicit(self):
        # 批23起紧急派单语义固定：夜间提交的紧急任务顺延到下一工作时段开始，永不在深夜推送打扰；
        # urgent_after_hours 键已整体移除，未知配置键必须被拒绝。
        self.clock.set('2026-10-28T20:00:00');a=self.create('夜间紧急',True)
        self.assertEqual(self.task(a)['status'],'queued')
        with self.assertRaises(self.ops.Error):
            self.call('/settings',{'urgent_after_hours':True},boss=True)
        self.clock.set('2026-10-29T09:30:00');self.ops.tick(False)
        self.assertEqual(self.task(a)['status'],'active');self.clock.advance(120)
        self.assertEqual(self.task(a)['processing_seconds'],120)
    def test_long_task_is_station_only(self):
        self.call('/settings',{'long_task_minutes':1},boss=True);a=self.create();self.clock.advance(120);self.ops.tick(False)
        self.assertTrue(self.task(a)['long_running'])
        with self.ops.db() as db:self.assertEqual(db.execute('SELECT COUNT(*) FROM notifications WHERE user_id=1').fetchone()[0],0)
    def test_reports_and_duration_exclude_wait_pause_night(self):
        a=self.create();self.clock.advance(300);self.call('/tasks/'+a+'/pause',{'reason':'休息','progress':'完成一半'});self.clock.advance(1000)
        self.call('/tasks/'+a+'/resume',{});self.clock.advance(120);self.call('/tasks/'+a+'/complete',{})
        report=self.ops.reports(next(iter([]),None),self.employee,False,1) if False else None
        with self.ops.db() as db:report=self.ops.reports(db,self.employee,False,7)
        day=report['daily'][-1];self.assertEqual(day['submitted'],1);self.assertEqual(day['paused'],1);self.assertEqual(day['processing_seconds'],420)
        for days in [1,7,14,30]:
            with self.ops.db() as db:self.assertEqual(len(self.ops.reports(db,self.employee,False,days)['daily']),days)
    def test_schedule_changes_do_not_rewrite_historical_time(self):
        a=self.create();self.clock.advance(1800);self.call('/settings',{'start_hour':10},boss=True);self.clock.advance(600);self.call('/tasks/'+a+'/complete',{})
        self.assertEqual(self.task(a)['elapsed_seconds'],1800)
        with self.ops.db() as db:report=self.ops.reports(db,self.employee,False,1)
        self.assertEqual(report['daily'][0]['processing_seconds'],1800)
    def test_restart_and_backup_restore(self):
        a=self.create();self.call('/tasks/'+a+'/pause',{'reason':'缺货','progress':'已处理5个'})
        self.ops=Operations(self.base,Error,self.lock,self.clock);self.assertEqual(self.task(a)['progress'],'已处理5个')
        dest=Path(self.tmp.name)/'restored.db'
        with sqlite3.connect(self.base.config['operations_db']) as source, sqlite3.connect(dest) as backup:source.backup(backup)
        restored=Operations(Base(dest),Error,self.lock,self.clock)
        result=restored.route(self.employee,False,'GET','/api/v1/ops/bootstrap',b'')
        self.assertEqual(result['tasks'][0]['status'],'paused')
        with restored.db() as db:self.assertEqual(db.execute('PRAGMA integrity_check').fetchone()[0],'ok')
    def test_engine_job_retry_and_reconciliation_marker(self):
        a=self.create();calls=[]
        def failing(*args):raise OSError('offline')
        self.ops.engine=failing;self.ops.tick()
        with self.ops.db() as db:job=dict(db.execute('SELECT * FROM engine_outbox').fetchone())
        self.assertEqual(job['status'],'retry');self.assertEqual(job['attempts'],1)
        self.base.config['engine_project_id']=10
        def successful(method,path,value=None):
            calls.append((method,path,value))
            if method=='GET' and path.startswith('/tasks?'):return [{'id':99,'title':'OPS:'+a,'project_id':10,'assignees':[{'id':2}]}]
            return {}
        self.ops.engine=successful;self.clock.advance(10);self.ops.tick()
        self.assertFalse(any(method=='PUT' for method,_,_ in calls))
        self.assertEqual(self.task(a)['engine_id'],99)
    def test_engine_evidence_locked_after_completion_submission(self):
        a=self.create()
        with self.ops.db() as db:db.execute('UPDATE tasks SET engine_id=33 WHERE id=?',(a,))
        self.ops.guard_engine_edit(33,self.employee);self.call('/tasks/'+a+'/complete',{})
        self.assertDenied(lambda:self.ops.guard_engine_edit(33,self.employee),403)
    def test_push_not_claimed_configured_without_keys(self):
        self.create();self.ops.tick(False);boot=self.bootstrap()
        self.assertFalse(boot['push']['configured'])
        self.assertTrue(all(n['attempted_at'] is None and n['push_status']=='not_configured' for n in boot['notifications']))
    def test_bad_inputs_do_not_create_events(self):
        a=self.create();before=len(self.call('/tasks/'+a)['events'])
        self.assertDenied(lambda:self.call('/tasks/'+a+'/pause',{'reason':None,'progress':'x'}),400)
        self.assertDenied(lambda:self.call('/settings',{'start_hour':18,'end_hour':9},boss=True),400)
        self.assertEqual(len(self.call('/tasks/'+a)['events']),before)

    def test_engine_read_checks_assignment(self):
        a=self.create()
        with self.ops.db() as db:db.execute('UPDATE tasks SET engine_id=88 WHERE id=?',(a,))
        self.ops.guard_engine_read(88,self.employee)
        self.assertDenied(lambda:self.ops.guard_engine_read(88,self.other),403)
        self.assertDenied(lambda:self.ops.guard_engine_read(999,self.employee),403)

    def test_engine_retry_is_boss_only_and_audited(self):
        self.create()
        self.assertDenied(lambda:self.call('/engine/retry',{}),403)
        self.call('/engine/retry',{},boss=True)
        with self.ops.db() as db:self.assertEqual(db.execute("SELECT COUNT(*) FROM events WHERE action='engine_retry'").fetchone()[0],1)

    def test_urgent_reply_ack_returns_to_urgent_then_original(self):
        original=self.create('普通任务');urgent=self.create('紧急任务',True)
        self.call('/tasks/'+urgent+'/problem',{'kind':'aftersale','summary':'待老板决定','detail':{'description':'模拟售后'}})
        self.assertEqual(self.task(original)['status'],'active')
        r=next(r for r in self.bootstrap(True)['requests']if r['task_id']==urgent)
        self.call('/requests/'+r['id']+'/reply',{'decision':'reply','note':'继续处理'},boss=True)
        self.ops.tick(False);n=next(n for n in self.bootstrap()['notifications']if n['request_id']==r['id']and n['kind']=='reply')
        self.call('/notifications/'+n['id']+'/ack',{})
        self.assertEqual(self.task(urgent)['status'],'active');self.assertEqual(self.task(original)['status'],'interrupted')
        self.call('/tasks/'+urgent+'/complete',{});self.assertEqual(self.task(original)['status'],'active')

    def test_changed_hours_reschedule_unsent_messages_and_queued_tasks(self):
        self.clock.set('2026-10-28T20:00:00');tid=self.create()
        self.call('/settings',{'start_hour':10},boss=True)
        self.clock.set('2026-10-29T09:00:00');self.ops.tick(False)
        self.assertEqual(self.bootstrap()['notifications'],[]);self.assertEqual(self.task(tid)['status'],'queued')
        self.clock.set('2026-10-29T10:00:00');self.ops.tick(False)
        self.assertTrue(self.bootstrap()['notifications']);self.assertEqual(self.task(tid)['status'],'active')

    def test_station_message_can_be_acknowledged_immediately(self):
        self.create();notice=self.bootstrap()['notifications'][0]
        self.assertIsNotNone(notice['available_at'])
        self.call('/notifications/'+notice['id']+'/ack',{})
        self.assertIsNotNone(self.bootstrap()['notifications'][0]['confirmed_at'])

if __name__=='__main__':unittest.main(verbosity=2)
