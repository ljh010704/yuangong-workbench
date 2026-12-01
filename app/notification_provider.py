"""Optional notification delivery; durable jobs never replace workstation confirmations."""
from datetime import datetime, timedelta
import hashlib
import http.client
import ipaddress
import json
import math
import os
from pathlib import Path
import sqlite3
import socket
import ssl
import subprocess
import threading
import time
from urllib.request import Request, build_opener, HTTPRedirectHandler
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

TZ = ZoneInfo('Asia/Shanghai')
LABELS = {'pending':'待发送','retry':'等待重试','sending':'正在请求','accepted':'服务商已受理（不等于已送达）',
          'dry_run':'模拟完成，未发送微信','blocked':'已暂停，请检查绑定或额度','cancelled':'已取消发送',
          'expired':'超过有效期，不再补发','uncertain':'结果未知，停止自动重发'}


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None  # Credentials must never follow a redirect to another host.


class PushPlusProvider:
    name = 'pushplus_wechat'

    def __init__(self, source_address=None):
        self.source_address = source_address
        if source_address is not None:
            address = ipaddress.IPv4Address(source_address)
            if not address.is_private or address.is_loopback:
                raise ValueError('Direct transport requires the configured private LAN address')

    def direct(self, value):
        # Resolve outside Clash fake-IP, but always verify the fixed official hostname certificate.
        answer = subprocess.run(['/usr/bin/dig', '-4', '-b', self.source_address, '@223.5.5.5',
                                 'www.pushplus.plus', 'A', '+short', '+time=2', '+tries=1'],
                                capture_output=True, text=True, timeout=4, check=True)
        addresses = []
        for line in answer.stdout.splitlines():
            try:
                address = ipaddress.IPv4Address(line.strip())
                if address.is_global:
                    addresses.append(str(address))
            except ipaddress.AddressValueError:
                pass
        if not addresses:
            raise OSError('Official endpoint resolution failed')
        source = self.source_address
        class Connection(http.client.HTTPSConnection):
            def connect(connection):
                raw = socket.create_connection((addresses[0], 443), timeout=8, source_address=(source, 0))
                try:
                    connection.sock = connection._context.wrap_socket(raw, server_hostname='www.pushplus.plus')
                except Exception:
                    raw.close()
                    raise
        connection = Connection('www.pushplus.plus', timeout=8, context=ssl.create_default_context())
        try:
            connection.request('POST', '/send', body=json.dumps(value, ensure_ascii=False).encode(),
                               headers={'Host': 'www.pushplus.plus', 'Content-Type': 'application/json'})
            response = connection.getresponse()
            if not 200 <= response.status < 300:
                raise OSError('Official endpoint did not accept HTTP request')
            return json.loads(response.read(32768))
        finally:
            connection.close()

    def send(self, token, payload):
        # Only the fixed official HTTPS endpoint; no secret in URL, logs or returned errors.
        if self.source_address is not None:
            result = self.direct({**payload, 'token': token})
            code = result.get('code')
            return code if type(code) is int else -1
        request = Request('https://www.pushplus.plus/send',
                          data=json.dumps({**payload, 'token':token}, ensure_ascii=False).encode(),
                          headers={'Content-Type':'application/json'}, method='POST')
        with build_opener(NoRedirect()).open(request, timeout=8) as response:
            result = json.loads(response.read(32768))
        code = result.get('code')
        return code if type(code) is int else -1


class NotificationDelivery:
    def __init__(self, ops, provider=None):
        self.ops = ops
        self.provider = provider or PushPlusProvider(ops.base.config.get('pushplus_source_address'))
        self.send_lock = threading.Lock()
        with ops.db() as db:
            db.executescript('''
            CREATE TABLE IF NOT EXISTS notification_channel_meta(id INTEGER PRIMARY KEY, activated REAL NOT NULL);
            CREATE TABLE IF NOT EXISTS notification_delivery(
              notification_id TEXT PRIMARY KEY, user_id INTEGER NOT NULL, status TEXT NOT NULL,
              mode TEXT NOT NULL, account_key TEXT, content_hash TEXT NOT NULL, created REAL NOT NULL,
              next_attempt REAL NOT NULL, attempted_at REAL, accepted_at REAL, attempts INTEGER NOT NULL DEFAULT 0,
              last_error TEXT NOT NULL DEFAULT '');
            CREATE TABLE IF NOT EXISTS notification_attempts(
              id INTEGER PRIMARY KEY, notification_id TEXT NOT NULL, account_key TEXT NOT NULL,
              content_hash TEXT NOT NULL, started REAL NOT NULL, finished REAL, outcome TEXT NOT NULL,
              latency_ms INTEGER);
            CREATE INDEX IF NOT EXISTS notification_attempt_account ON notification_attempts(account_key,started);
            CREATE TABLE IF NOT EXISTS notification_account_blocks(account_key TEXT PRIMARY KEY, reason TEXT NOT NULL);
            INSERT OR IGNORE INTO schema_version VALUES(3);
            ''')
            db.execute('INSERT OR IGNORE INTO notification_channel_meta VALUES(1,?)',(ops.clock(),))
            # shortcut: uncertain requests are not retried after a crash; provider has no send idempotency key.
            # Station messages survive; upgrade to reconciliation if a trusted receipt API is added.
            db.execute("UPDATE notification_delivery SET status='uncertain',last_error='服务重启时发送结果未知，避免重复微信' WHERE status='sending'")
            db.execute("UPDATE notification_attempts SET outcome='uncertain',finished=? WHERE outcome='sending'",(ops.clock(),))

    def config(self):
        path = self.ops.base.config.get('notification_config_file')
        if not path:
            return {'enabled':False,'mode':'dry_run','targets':{}}, ''
        try:
            p = Path(path)
            info = p.stat()
            if info.st_uid != os.getuid() or info.st_mode & 0o077:
                raise ValueError()
            cfg = json.loads(p.read_text())
            if cfg.get('provider') != 'pushplus_wechat' or cfg.get('mode') not in ('dry_run','live'):
                raise ValueError()
            if type(cfg.get('enabled')) is not bool or not isinstance(cfg.get('targets'),dict):
                raise ValueError()
            if cfg['mode']=='live' and (type(cfg.get('live_since')) not in (int,float) or not math.isfinite(cfg['live_since']) or cfg['live_since']<=0 or cfg['live_since']>self.ops.clock()):
                return {**cfg,'enabled':False}, '真实发送必须设置本次启用起点，历史消息不补发'
            if cfg['mode']=='live' and self.ops.base.config.get('demo_clock'):
                return {**cfg,'enabled':False}, '模拟业务时钟禁止真实微信发送'
            return cfg, ''
        except Exception:
            return {'enabled':False,'mode':'dry_run','targets':{}}, '通知配置无法读取或权限不安全，需本机600权限'

    def save(self,cfg):
        path=Path(self.ops.base.config['notification_config_file'])
        temp=path.with_suffix('.tmp')
        fd=os.open(temp,os.O_CREAT|os.O_TRUNC|os.O_WRONLY,0o600)
        with os.fdopen(fd,'w') as f:json.dump(cfg,f,ensure_ascii=False,indent=2)
        os.replace(temp,path);path.chmod(0o600)

    def bind(self,db,uid,value):
        """本人网页自助绑定：令牌只进入本机0600配置，不经过他人。"""
        token=str(value.get('token') or '').strip()
        self.ops.require(len(token)>=16,'令牌无效：至少16个字符')
        self.ops.require(value.get('confirm') is True,'请先勾选“已在PushPlus核对实名认证要求、当日额度与接收开关”')
        cfg,error=self.config()
        self.ops.require(not error, error or '通知配置不可用')
        targets=cfg['targets']
        for other,t in targets.items():
            if str(other)!=str(uid) and isinstance(t,dict) and t.get('token')==token:
                self.ops.require(False,'两个身份不能共用同一发送令牌')
        was_bound=bool(targets.get(str(uid),{}).get('token'))
        role='boss' if uid in self.ops.base.config['supervisor_ids'] else 'employee'
        targets[str(uid)]={'role':role,'token':token,'recipient_verified':True,
            'quota_verified_on':datetime.fromtimestamp(self.ops.clock(),TZ).date().isoformat(),
            'daily_limit':200,'minute_limit':5,'same_content_hour_limit':3}
        if was_bound:cfg['mode']='dry_run'  # 换令牌后需本人重新手机核对，期间不真实外发
        self.save(cfg)
        return {'message':('绑定完成。下一条给你的通知将发送到你的微信，请核对内容与身份后在工作台点击收到。' if not was_bound
            else '新令牌已保存；渠道已切回本机模拟，请在手机核对后由老板重新启用真实发送。')}

    def target(self, cfg, uid):
        value = cfg.get('targets',{}).get(str(uid))
        boss = uid in self.ops.base.config['supervisor_ids']
        employee = uid in [e['id'] for e in self.ops.base.config['employees']]
        if not isinstance(value,dict) or not (boss or employee) or value.get('role') != ('boss' if boss else 'employee'):
            return None, '接收身份未正确绑定'
        if cfg['mode']=='live':
            token = value.get('token','')
            if not isinstance(token,str) or len(token)<16 or not value.get('recipient_verified'):
                return None, '接收人令牌或绑定确认缺失'
            if any(str(other)!=str(uid) and t.get('token')==token for other,t in cfg['targets'].items() if isinstance(t,dict)):
                return None, '老板与员工不得共用同一发送令牌'
            try:
                checked = datetime.fromisoformat(value['quota_verified_on']).date()
                today = datetime.fromtimestamp(self.ops.clock(),TZ).date()
                if not 0 <= (today-checked).days <= 30:raise ValueError()
                if not all(type(value[k]) is int and 0<value[k]<=limit for k,limit in [('daily_limit',200),('minute_limit',5),('same_content_hour_limit',3)]):raise ValueError()
                url = urlsplit(cfg['workbench_url'])
                if not (url.scheme=='https' and url.hostname and not url.username and not url.password and not url.query and not url.fragment):raise ValueError()
            except Exception:
                return None, '需核实实际账号额度、核查日期和HTTPS工作台地址'
        return value, ''

    def payload(self, db, n, cfg):
        # Deliberately exclude task title, summary, detail, order/customer/cost fields and shop names.
        label = {'dispatch':'您有新的工作任务','reply':'老板已回复，请查看处理意见',
                 'reminder':'您有尚未确认的工作消息','request':'员工有紧急事项需要您处理'}[n['kind']]
        aliases = []
        if n['task_id']:
            row = db.execute('SELECT shop_ids FROM tasks WHERE id=?',(n['task_id'],)).fetchone()
            if row:
                for shop in json.loads(row['shop_ids']):
                    alias = db.execute('SELECT alias FROM shops WHERE id=?',(shop,)).fetchone()
                    if alias and alias[0] in ('A','B','C'):aliases.append(alias[0]+'店')
        content = label+'。\n店铺：'+('、'.join(aliases) or '工作台')+'\n请登录工作台查看详情并点击收到。'
        url = cfg.get('workbench_url','')
        parsed = urlsplit(url)
        if parsed.scheme=='https' and parsed.hostname and not parsed.username and not parsed.password and not parsed.query and not parsed.fragment:
            content+='\n'+url.rstrip('/')+'/workbench'
        return {'title':'【抖店运营工作台】','content':content,'template':'txt','channel':'wechat'}

    def enqueue(self, db):
        cfg, error = self.config()
        if not cfg.get('enabled') or error:return
        since = db.execute('SELECT activated FROM notification_channel_meta WHERE id=1').fetchone()[0]
        if cfg['mode']=='live':since=max(since,cfg['live_since'])
        for row in db.execute("SELECT * FROM notifications WHERE created>=? AND kind IN ('dispatch','reply','reminder','request')",(since,)).fetchall():
            n = dict(row)
            if db.execute('SELECT 1 FROM notification_handoffs WHERE notification_id=?',(n['id'],)).fetchone():continue
            if db.execute('SELECT 1 FROM notification_retractions WHERE notification_id=?',(n['id'],)).fetchone():continue
            if n['task_id']:
                task=db.execute('SELECT status FROM tasks WHERE id=?',(n['task_id'],)).fetchone()
                if task and task['status'] in ('retired','archived'):continue
                case=db.execute('SELECT owner_id FROM aftersale_cases WHERE task_id=?',(n['task_id'],)).fetchone()
                if case and n['user_id'] not in self.ops.base.config['supervisor_ids'] and case['owner_id']!=n['user_id']:continue
            boss = n['user_id'] in self.ops.base.config['supervisor_ids']
            if boss and not (n['kind']=='request' and n['urgent']):continue
            if not boss and n['kind']=='request':continue
            # Completion replies remain in the workstation; no routine completion WeChat.
            if n['request_id']:
                request = db.execute('SELECT kind FROM requests WHERE id=?',(n['request_id'],)).fetchone()
                if request and request[0]=='completion':continue
            payload = self.payload(db,n,cfg)
            digest = hashlib.sha256(json.dumps(payload,sort_keys=True,ensure_ascii=False).encode()).hexdigest()
            db.execute('INSERT OR IGNORE INTO notification_delivery(notification_id,user_id,status,mode,content_hash,created,next_attempt) VALUES(?,?,?,?,?,?,?)',
                       (n['id'],n['user_id'],'pending',cfg['mode'],digest,n['created'],n['due_at']))

    def prepare(self):
        cfg, error = self.config()
        if not cfg.get('enabled') or error:return None
        now = self.ops.clock()
        with self.ops.lock, self.ops.db() as db:
            self.enqueue(db)
            rows = db.execute("SELECT d.*,n.task_id,n.request_id,n.kind,n.urgent,n.confirmed_at,n.dedupe FROM notification_delivery d JOIN notifications n ON n.id=d.notification_id WHERE d.status IN ('pending','retry') AND d.next_attempt<=? ORDER BY n.urgent DESC,d.created LIMIT 100",(now,)).fetchall()
            for row in rows:
                job=dict(row); nid=job['notification_id']
                if db.execute('SELECT 1 FROM notification_handoffs WHERE notification_id=?',(nid,)).fetchone():
                    db.execute("UPDATE notification_delivery SET status='cancelled',last_error='消息已随案件交接' WHERE notification_id=?",(nid,));continue
                if db.execute('SELECT 1 FROM notification_retractions WHERE notification_id=?',(nid,)).fetchone():
                    db.execute("UPDATE notification_delivery SET status='cancelled',last_error='消息已撤回' WHERE notification_id=?",(nid,));continue
                if job['task_id']:
                    task=db.execute('SELECT status FROM tasks WHERE id=?',(job['task_id'],)).fetchone()
                    if task and task['status'] in ('retired','archived'):
                        db.execute("UPDATE notification_delivery SET status='cancelled',last_error='任务已移出当前工作' WHERE notification_id=?",(nid,));continue
                def defer(status, reason, until=None):
                    db.execute('UPDATE notification_delivery SET status=?,last_error=?,next_attempt=? WHERE notification_id=?',(status,reason,until or now,nid))
                confirmed=job['confirmed_at'] is not None
                if job['kind']=='reminder':
                    original=db.execute('SELECT confirmed_at FROM notifications WHERE id=?',(job['dedupe'].removeprefix('reminder:'),)).fetchone()
                    confirmed=confirmed or (original is not None and original[0] is not None)
                if confirmed:defer('cancelled','工作台已确认');continue
                if cfg['mode']=='live' and job['created'] < cfg['live_since']:
                    defer('cancelled','早于本次启用起点，不补发历史消息');continue
                if now-job['created']>86400*14:defer('expired','超过14天，不补发过期提醒');continue
                # Urgent help for the boss may bypass quiet hours; everything else (incl. urgent dispatch)
                # waits for the next working moment — no night pushes.
                urgent_help = job['kind']=='request' and job['urgent']
                from operations import next_work
                settings=self.ops.settings(db)
                if not urgent_help:
                    due=self.ops.leave.next_work(db,job['user_id'],now,settings)
                    if due>now:defer('pending','等待下一工作时段',due);continue
                target, reason = self.target(cfg,job['user_id'])
                if target is None:defer('blocked',reason);continue
                payload=self.payload(db,job,cfg)
                job['content_hash']=hashlib.sha256(json.dumps(payload,sort_keys=True,ensure_ascii=False).encode()).hexdigest()
                db.execute('UPDATE notification_delivery SET content_hash=? WHERE notification_id=?',(job['content_hash'],nid))
                if cfg['mode']=='dry_run':
                    defer('dry_run','仅模拟，未调用PushPlus');continue
                # Dry-run jobs never silently become live sends after changing configuration.
                if job['mode']!='live':defer('dry_run','模拟队列不转换为真实发送');continue
                account=hashlib.sha256(target['token'].encode()).hexdigest()
                if db.execute('SELECT 1 FROM notification_account_blocks WHERE account_key=?',(account,)).fetchone():
                    defer('blocked','服务商账号受限或绑定无效，已停止请求');continue
                start=datetime.fromtimestamp(now,TZ).replace(hour=0,minute=0,second=0,microsecond=0).timestamp()
                attempts=[dict(r) for r in db.execute('SELECT * FROM notification_attempts WHERE account_key=? AND started>=?',(account,min(start,now-3600)))]
                minute=[a for a in attempts if now-a['started']<60]
                hour=[a for a in attempts if now-a['started']<3600 and a['content_hash']==job['content_hash']]
                if sum(a['started']>=start for a in attempts)>=target['daily_limit']:
                    defer('pending','本机日额度用尽，暂停至次日',start+86400);continue
                if len(minute)>=target['minute_limit']:
                    defer('pending','本机分钟限流',min(a['started'] for a in minute)+60.01);continue
                if len(hour)>=target['same_content_hour_limit']:
                    defer('pending','同内容小时限流',min(a['started'] for a in hour)+3600.01);continue
                # Persist an attempt before the HTTP call; failures and uncertain calls consume local quota.
                cursor=db.execute("INSERT INTO notification_attempts(notification_id,account_key,content_hash,started,outcome) VALUES(?,?,?,?,'sending')",(nid,account,job['content_hash'],now))
                db.execute("UPDATE notification_delivery SET status='sending',account_key=?,attempts=attempts+1,attempted_at=?,last_error='' WHERE notification_id=?",(account,now,nid))
                return job,target,payload,account,cursor.lastrowid
        return None

    def step(self):
        if not self.send_lock.acquire(blocking=False):return
        try:
            prepared=self.prepare()
            if not prepared:return
            job,target,payload,account,attempt_id=prepared
            before=time.monotonic()
            try:
                code=self.provider.send(target['token'],payload)
            except Exception:
                # A timeout may have reached the service: auto retry would risk duplicate WeChat.
                code=None
            latency=int((time.monotonic()-before)*1000)
            now=self.ops.clock(); status='accepted' if code==200 else 'uncertain'
            reason='' if code==200 else '网络或响应结果未知，保留站内消息，停止自动重发'
            until=now
            if code in (900,903,905,401,403):
                status='blocked';reason={900:'服务商限制请求，需人工核对解限时间',903:'接收令牌无效',905:'账号尚未实名认证',401:'请求未授权',403:'请求来源未授权'}[code]
            elif code in (500,600):
                status='retry' if job['attempts']+1<3 else 'blocked'
                reason='服务商明确失败，等待有限重试' if status=='retry' else '重试已达3次，保留站内消息'
                until=now+60*2**job['attempts']
            elif code not in (200,None):
                status='blocked';reason='服务商返回未支持的错误，已停止自动发送'
            with self.ops.lock, self.ops.db() as db:
                db.execute('UPDATE notification_attempts SET finished=?,outcome=?,latency_ms=? WHERE id=?',(now,status,latency,attempt_id))
                db.execute('UPDATE notification_delivery SET status=?,next_attempt=?,accepted_at=?,last_error=? WHERE notification_id=?',
                           (status,until,now if status=='accepted' else None,reason,job['notification_id']))
                if code in (900,903,905,401,403):db.execute('INSERT OR REPLACE INTO notification_account_blocks VALUES(?,?)',(account,reason))
        finally:self.send_lock.release()

    def resume(self, db, uid):
        cfg,error=self.config()
        target,reason=self.target(cfg,uid)
        self.ops.require(cfg.get('enabled') and cfg.get('mode')=='live' and not error and target is not None,
                         reason or error or '仅真实已核实的渠道可人工恢复')
        account=hashlib.sha256(target['token'].encode()).hexdigest()
        db.execute('DELETE FROM notification_account_blocks WHERE account_key=?',(account,))
        # Unknown outcomes are deliberately excluded: manual recovery cannot cause uncertain duplicate sends.
        db.execute("UPDATE notification_delivery SET status='pending',next_attempt=?,last_error='' WHERE user_id=? AND status='blocked' AND mode='live'",(self.ops.clock(),uid))
        return {'message':'已恢复明确失败的通知；结果未知、已受理和历史模拟记录不会重发'}

    def summary(self, db, uid, boss):
        cfg,error=self.config();now=self.ops.clock();where='' if boss else ' AND user_id=?';args=() if boss else (uid,)
        jobs=[dict(r) for r in db.execute('SELECT notification_id,user_id,status,mode,created,attempts,last_error,attempted_at,accepted_at FROM notification_delivery WHERE created>=?'+where+' ORDER BY created DESC',(now-86400*14,*args))]
        attempts=[dict(r) for r in db.execute('SELECT a.started,a.finished,a.outcome,a.latency_ms FROM notification_attempts a JOIN notification_delivery d ON d.notification_id=a.notification_id WHERE a.started>=?'+('' if boss else ' AND d.user_id=?'),(now-86400*14,*args))]
        daily=[]
        for offset in range(13,-1,-1):
            day=(datetime.fromtimestamp(now,TZ)-timedelta(days=offset)).date()
            a=[r for r in attempts if datetime.fromtimestamp(r['started'],TZ).date()==day]
            delays=[r['accepted_at']-r['created'] for r in jobs if r['accepted_at'] and datetime.fromtimestamp(r['accepted_at'],TZ).date()==day]
            daily.append({'date':str(day),'attempts':len(a),'accepted':sum(r['outcome']=='accepted' for r in a),
                          'failures':sum(r['outcome'] not in ('accepted','sending') for r in a),
                          'average_request_ms':round(sum(r['latency_ms'] or 0 for r in a)/len(a)) if a else None,
                          'average_queue_seconds':round(sum(delays)/len(delays)) if delays else None})
        targets=[]
        blocked_by={}
        for r in jobs:
            if r['status']=='blocked':blocked_by[r['user_id']]=blocked_by.get(r['user_id'],0)+1
        users=self.ops.base.config['supervisor_ids']+[e['id'] for e in self.ops.base.config['employees']]
        for user in users if boss else [uid]:
            target,reason=self.target(cfg,user)
            targets.append({'user_id':user,'role':'老板' if user in self.ops.base.config['supervisor_ids'] else '员工',
                            'ready':target is not None,'message':reason or ('仅模拟，未绑定真实微信' if cfg.get('mode')=='dry_run' else '已配置，核验有效'),
                            'quota_verified_on':target.get('quota_verified_on') if target else None,
                            'blocked':blocked_by.get(user,0),
                            'bind':None if target else 'python3 configure_notifications.py --bind-user '+str(user)})
        return {'provider':'pushplus_wechat','mode':cfg.get('mode','dry_run'),'enabled':cfg.get('enabled',False),
                'error':error,'targets':targets,'daily':daily,'records':[{**r,'label':LABELS.get(r['status'],r['status'])} for r in jobs[:100]],
                'totals':{'attempts':len(attempts),'accepted':sum(r['outcome']=='accepted' for r in attempts),
                          'failures':sum(r['outcome'] not in ('accepted','sending') for r in attempts),
                          'simulated':sum(r['status']=='dry_run' for r in jobs)},
                'note':'服务商受理不等于手机送达或阅读；请本人核对微信，并在工作台点击收到。'}

    def run(self):
        while True:
            try:self.step()
            except Exception:print('notification worker: delivery unavailable',flush=True)
            time.sleep(2)
