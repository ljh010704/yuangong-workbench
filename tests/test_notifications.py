from datetime import datetime
import json
from pathlib import Path
import sys
import tempfile
import threading
import unittest
import uuid
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'app'))
from operations import Operations, TZ
from notification_provider import NotificationDelivery, PushPlusProvider
from test_operations import Base, Clock, Error


class Provider:
    def __init__(self,*codes):self.codes=list(codes) or [200];self.calls=[]
    def send(self,token,payload):
        self.calls.append((token,payload))
        result=self.codes[min(len(self.calls)-1,len(self.codes)-1)]
        if isinstance(result,Exception):raise result
        return result


class NotificationTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name);self.clock=Clock();self.base=Base(self.root/'ops.db');self.lock=threading.RLock()
        self.ops=Operations(self.base,Error,self.lock,self.clock);self.provider=Provider();self.ops.delivery.provider=self.provider
        self.cfg={'provider':'pushplus_wechat','enabled':True,'mode':'live','live_since':self.clock()-86400,'workbench_url':'https://example.duckdns.org','targets':{}}
        for uid,role in [(1,'boss'),(2,'employee')]:
            self.cfg['targets'][str(uid)]={'role':role,'token':'secret-target-'+str(uid)+'-aaaaaaaa','recipient_verified':True,'quota_verified_on':'2026-10-28','daily_limit':200,'minute_limit':5,'same_content_hour_limit':3}
        self.path=self.root/'notifications.json';self.base.config['notification_config_file']=str(self.path);self.save()
        with self.ops.db() as db:self.shops=[r['id'] for r in db.execute('SELECT id FROM shops')]
    def tearDown(self):self.tmp.cleanup()
    def save(self):self.path.write_text(json.dumps(self.cfg));self.path.chmod(0o600)
    def call(self,path,value=None,boss=False):
        with self.lock:return self.ops.route({'id':1 if boss else 2,'username':'user'},boss,'POST' if value is not None else 'GET','/api/v1/ops'+path,json.dumps(value).encode() if value is not None else b'',str(uuid.uuid4()))
    def create(self,title='客户张三 电话13800000000 订单123 利润999'):
        return self.call('/tasks',{'title':title,'instructions':'采购账号秘密','employee_id':2,'shop_ids':self.shops},True)['id']
    def step(self):self.ops.tick(False);self.ops.delivery.step()
    def records(self):return self.call('/notification-channel',boss=True)['records']
    def status(self):return self.records()[0]['status']
    def test_role_routing_privacy_and_no_false_confirmation(self):
        tid=self.create();self.step();token,payload=self.provider.calls[0]
        self.assertEqual(token,self.cfg['targets']['2']['token'])
        text=json.dumps(payload,ensure_ascii=False)
        for sensitive in ['张三','13800000000','订单123','999','采购账号','secret-target']:self.assertNotIn(sensitive,text)
        self.assertEqual(payload['channel'],'wechat');self.assertEqual(self.status(),'accepted')
        self.assertIsNone(self.call('/bootstrap')['notifications'][0]['confirmed_at'])
        self.call('/tasks/'+tid+'/problem',{'kind':'help','urgent':True,'summary':'系统故障','detail':{}})
        self.step();self.assertEqual(self.provider.calls[-1][0],self.cfg['targets']['1']['token'])
    def test_ordinary_help_and_completion_never_wechat_boss(self):
        tid=self.create();self.step();self.call('/tasks/'+tid+'/problem',{'kind':'help','summary':'普通求助','detail':{}});self.step()
        self.assertEqual(len(self.provider.calls),1)
        other=self.create('第二项');self.step();self.call('/tasks/'+other+'/complete',{});self.step()
        self.assertTrue(all(token==self.cfg['targets']['2']['token'] for token,p in self.provider.calls))
    def test_all_boss_reply_kinds_and_completion_exception(self):
        tid=self.create();self.step();self.call('/tasks/'+tid+'/problem',{'kind':'help','summary':'请回复','detail':{}})
        r=self.call('/bootstrap',boss=True)['requests'][0]
        self.call('/requests/'+r['id']+'/reply',{'decision':'reply','note':'含利润999不得外传'},True);self.step()
        self.assertEqual(len(self.provider.calls),2);self.assertIn('老板已回复',self.provider.calls[-1][1]['content'])
        self.assertNotIn('999',self.provider.calls[-1][1]['content'])
    def test_duplicate_tick_restart_no_repeat(self):
        self.create();self.step();self.step();self.ops=Operations(self.base,Error,self.lock,self.clock);self.ops.delivery.provider=self.provider;self.step()
        self.assertEqual(len(self.provider.calls),1)
    def test_ack_before_send_cancels(self):
        self.create();n=self.call('/bootstrap')['notifications'][0];self.call('/notifications/'+n['id']+'/ack',{});self.step()
        self.assertFalse(self.provider.calls);self.assertEqual(self.status(),'cancelled')
    def test_same_token_or_role_mismatch_rejected(self):
        self.cfg['targets']['1']['token']=self.cfg['targets']['2']['token'];self.save();self.create();self.step()
        self.assertFalse(self.provider.calls);self.assertEqual(self.status(),'blocked')
    def test_unverified_actual_quota_rejected(self):
        self.cfg['targets']['2']['quota_verified_on']='';self.save();self.create();self.step();self.assertFalse(self.provider.calls)
    def test_expired_quota_check_rejected(self):
        self.cfg['targets']['2']['quota_verified_on']='2025-01-01';self.save();self.create();self.step();self.assertFalse(self.provider.calls)
    def test_invalid_target_role_rejected(self):
        self.cfg['targets']['2']['role']='boss';self.save();self.create();self.step();self.assertEqual(self.status(),'blocked');self.assertFalse(self.provider.calls)
    def test_channel_failure_keeps_night_station_message_visible(self):
        self.path.chmod(0o644);self.clock.set('2026-10-28T18:00:00');self.create();self.step()
        self.assertTrue(self.call('/bootstrap')['notifications']);self.assertFalse(self.provider.calls)
    def test_unsafe_config_permissions_disable(self):
        self.path.chmod(0o644);self.create();self.step();self.assertFalse(self.provider.calls);self.assertTrue(self.call('/notification-channel',boss=True)['error'])
    def test_simulation_cannot_send_live(self):
        self.base.config['demo_clock']={'business_epoch':0,'wall_epoch':0};self.create();self.step();self.assertFalse(self.provider.calls)
    def test_dry_run_never_calls_provider_or_becomes_live_backlog(self):
        self.cfg['mode']='dry_run';self.save();self.create();self.step();self.assertEqual(self.status(),'dry_run');self.cfg['mode']='live';self.save();self.step();self.assertFalse(self.provider.calls)
    def test_minute_limit_and_failed_requests_count(self):
        self.cfg['targets']['2']['minute_limit']=1;self.save();self.provider.codes=[500,200]
        self.create();self.step();self.create('2');self.step();self.assertEqual(len(self.provider.calls),1)
        self.clock.advance(61);self.step();self.assertEqual(len(self.provider.calls),2)
    def test_daily_limit_stops_requests(self):
        self.cfg['targets']['2']['daily_limit']=1;self.save();self.create();self.step();self.create('2');self.step();self.assertEqual(len(self.provider.calls),1)
        self.assertTrue(any('日额度' in r['last_error'] for r in self.records()))
    def test_same_content_three_per_hour(self):
        for i in range(4):self.create(str(i));self.step();self.clock.advance(61)
        self.assertEqual(len(self.provider.calls),3)
        self.assertTrue(any('小时限流' in r['last_error'] for r in self.records()))
    def test_900_blocks_account_for_future_jobs(self):
        self.provider.codes=[900];self.create();self.step();self.create('新任务');self.step();self.assertEqual(len(self.provider.calls),1)
        self.assertEqual(self.call('/notification-channel',boss=True)['totals']['failures'],1)
    def test_903_and_905_stop_requests(self):
        self.provider.codes=[905];self.create();self.step();self.create('再次');self.step();self.assertEqual(len(self.provider.calls),1)
    def test_explicit_failure_retries_only_three_times(self):
        self.provider.codes=[500];self.create();self.step();self.clock.advance(61);self.step();self.clock.advance(121);self.step();self.clock.advance(121);self.step()
        self.assertEqual(len(self.provider.calls),3);self.assertEqual(self.status(),'blocked')
    def test_network_unknown_not_retried_or_secret_logged(self):
        self.provider.codes=[RuntimeError('secret-target-1-aaaaaaaa')];tid=self.create();self.step();self.clock.advance(180);self.step()
        self.assertEqual(len(self.provider.calls),1);self.assertEqual(self.status(),'uncertain')
        self.assertNotIn('secret-target',json.dumps(self.records()));self.assertEqual(self.call('/tasks/'+tid)['task']['status'],'active')
    def test_crash_inflight_becomes_uncertain(self):
        self.create();self.ops.tick(False);self.assertIsNotNone(self.ops.delivery.prepare())
        self.ops=Operations(self.base,Error,self.lock,self.clock);self.ops.delivery.provider=self.provider;self.step()
        self.assertEqual(self.status(),'uncertain');self.assertFalse(self.provider.calls)
    def test_night_station_visible_wechat_next_workday(self):
        self.call('/settings',{'workdays':[0,1,2,3,4]},True)
        self.clock.set('2026-10-30T18:00:00');self.create();self.step()
        self.assertTrue(self.call('/bootstrap')['notifications']);self.assertFalse(self.provider.calls)
        self.clock.set('2026-11-02T09:00:00');self.step();self.assertEqual(len(self.provider.calls),1)
    def test_urgent_help_bypasses_night(self):
        tid=self.create();self.step();self.clock.set('2026-10-28T18:00:00')
        self.call('/tasks/'+tid+'/problem',{'kind':'help','urgent':True,'summary':'紧急故障','detail':{}});self.step()
        self.assertEqual(len(self.provider.calls),2);self.assertEqual(self.provider.calls[-1][0],self.cfg['targets']['1']['token'])
    def test_reminder_once_and_cancel_if_original_acknowledged(self):
        self.create();self.step();self.clock.advance(900);self.ops.tick(False)
        notice=next(n for n in self.call('/bootstrap')['notifications'] if n['kind']=='dispatch')
        self.call('/notifications/'+notice['id']+'/ack',{});self.step();self.clock.advance(900);self.step()
        self.assertEqual(len(self.provider.calls),1);self.assertEqual(sum(r['status']=='cancelled' for r in self.records()),1)
    def test_15_minute_reminder_once_wechat(self):
        self.create();self.step();self.clock.advance(900);self.step();self.clock.advance(900);self.step();self.step()
        self.assertEqual(len(self.provider.calls),2)
    def test_stats_and_employee_cannot_read_boss_history_or_secrets(self):
        tid=self.create();self.step();self.call('/tasks/'+tid+'/problem',{'kind':'aftersale','summary':'急','detail':{}});self.step()
        boss=self.call('/notification-channel',boss=True);employee=self.call('/notification-channel')
        self.assertEqual(boss['totals']['attempts'],2);self.assertEqual(employee['totals']['attempts'],1)
        self.assertEqual(len(boss['daily']),14);self.assertEqual(employee['targets'][0]['user_id'],2)
        self.assertNotIn('secret-target',json.dumps(boss));self.assertTrue(all(r['user_id']==2 for r in employee['records']))
    def test_unsafe_workbench_url_rejected(self):
        self.cfg['workbench_url']='https://user:password@example.com/?token=secret';self.save();self.create();self.step();self.assertFalse(self.provider.calls)
    def test_existing_notices_before_activation_not_replayed(self):
        with self.ops.db() as db:db.execute('UPDATE notification_channel_meta SET activated=?',(self.clock()+60,))
        self.create();self.step();self.assertFalse(self.records())
    def test_pending_job_survives_restart(self):
        self.create();self.ops.tick(False)
        self.ops=Operations(self.base,Error,self.lock,self.clock);self.ops.delivery.provider=self.provider;self.step();self.assertEqual(len(self.provider.calls),1)
    def test_quiet_time_change_rechecks_pending(self):
        self.clock.set('2026-10-28T08:30:00')
        with self.ops.db() as db:db.execute('UPDATE notification_channel_meta SET activated=?',(self.clock(),))
        self.create();self.step();self.assertFalse(self.provider.calls)
        self.call('/settings',{'start_hour':8},True);self.step();self.assertEqual(len(self.provider.calls),1)
    def test_external_network_does_not_hold_business_lock(self):
        tid=self.create();entered=threading.Event();release=threading.Event()
        class Slow:
            def send(inner,token,payload):entered.set();release.wait(2);return 200
        self.ops.delivery.provider=Slow();worker=threading.Thread(target=self.ops.delivery.step);worker.start()
        try:
            self.assertTrue(entered.wait(1));self.assertEqual(self.call('/tasks/'+tid)['task']['status'],'active')
        finally:release.set();worker.join(2)

    def test_live_activation_does_not_replay_older_messages(self):
        self.create();self.clock.advance(60);self.cfg['live_since']=self.clock();self.save();self.step()
        self.assertFalse(self.records());self.assertFalse(self.provider.calls)
    def test_missing_live_activation_disables_channel(self):
        self.cfg.pop('live_since');self.save();self.create();self.step();self.assertFalse(self.provider.calls)
        self.assertFalse(self.call('/notification-channel',boss=True)['enabled'])
    def test_manual_resume_requires_boss_and_does_not_replay_unknown(self):
        self.provider.codes=[900,200];self.create();self.step()
        with self.assertRaises(Error):self.call('/notification-channel/resume',{'user_id':2,'verified':True})
        self.call('/notification-channel/resume',{'user_id':2,'verified':True},True);self.step()
        self.assertEqual(len(self.provider.calls),2)
        self.assertEqual(self.status(),'accepted')
        with self.ops.db() as db:db.execute("UPDATE notification_delivery SET status='uncertain'")
        self.call('/notification-channel/resume',{'user_id':2,'verified':True},True);self.step()
        self.assertEqual(len(self.provider.calls),2)
    def test_limit_window_across_midnight_counts_previous_minute(self):
        self.cfg['targets']['1']['minute_limit']=1;self.save()
        self.clock.set('2026-10-28T23:59:45')
        with self.ops.db() as db:self.ops.notify(db,1,'紧急','秘密','request','late-1',urgent=True)
        self.step();self.assertEqual(len(self.provider.calls),1)
        self.clock.set('2026-10-29T00:00:10')
        with self.ops.db() as db:self.ops.notify(db,1,'紧急','秘密','request','late-2',urgent=True)
        self.step();self.assertEqual(len(self.provider.calls),1)
        self.clock.advance(36);self.step();self.assertEqual(len(self.provider.calls),2)
    def test_fixed_https_post_adapter(self):
        from unittest.mock import patch
        captured=[]
        class Response:
            def __enter__(self):return self
            def __exit__(self,*args):pass
            def read(self,limit):return b'{"code":200,"msg":"ok","data":"not-a-phone-receipt"}'
        class Opener:
            def open(self,request,timeout):captured.append((request,timeout));return Response()
        with patch('notification_provider.build_opener',return_value=Opener()):
            self.assertEqual(PushPlusProvider().send('private-token',{'channel':'wechat','content':'公开提醒'}),200)
        request,timeout=captured[0]
        self.assertEqual(request.full_url,'https://www.pushplus.plus/send');self.assertEqual(request.method,'POST')
        self.assertEqual(json.loads(request.data)['token'],'private-token');self.assertLessEqual(timeout,10)

if __name__=='__main__':unittest.main()
