#!/usr/bin/env python3
"""Local Vikunja approval policy. The upstream is reachable only via a private Unix socket."""
import argparse
from contextlib import contextmanager
from datetime import datetime, timezone
import http.client
import gzip
import hashlib
import hmac
import html
import mimetypes
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import re
import socket
import sqlite3
import threading
from urllib.parse import unquote, urlsplit

LOCK = threading.RLock()
HERE = Path(__file__).resolve().parent
app_dist = HERE / "dist-v2"
SAFE_ACCOUNT_WRITES = {
    '/api/v1/user/logout', '/api/v1/token/test',
    '/api/v1/user/password', '/api/v1/user/settings/general',
    '/api/v1/user/settings/email', '/api/v1/user/settings/avatar',
    '/api/v1/user/settings/avatar/upload',
}
PUBLIC_AUTH = {
    '/api/v1/login', '/api/v1/user/token/refresh',
    '/api/v1/user/password/token', '/api/v1/user/password/reset',
}
HOP_HEADERS = {'connection', 'keep-alive', 'transfer-encoding', 'te',
               'trailer', 'upgrade', 'proxy-authorization', 'proxy-authenticate',
               'content-length', 'x-http-method-override', 'x-method-override'}


import time

STORE_QUEUE_DB = HERE.parent / 'runtime' / 'store-queue.db'


def store_queue_db():
    st = sqlite3.connect(str(STORE_QUEUE_DB), timeout=10)
    st.execute('''CREATE TABLE IF NOT EXISTS store_queue(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        shop_name TEXT UNIQUE NOT NULL,
        status TEXT NOT NULL DEFAULT 'pending',
        created REAL, claimed_at REAL,
        last_collected_at REAL, item_count INTEGER DEFAULT 0,
        result_note TEXT DEFAULT '')''')
    st.commit()
    return st


def render_error_page(status, title, subtitle):
    code = html.escape(str(status))
    t = html.escape(str(title))
    sub = html.escape(str(subtitle))
    return f"""<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{code} · 展秋运营工作台</title><style>
*{{box-sizing:border-box}} body{{margin:0;min-height:100vh;display:grid;place-items:center;padding:20px;font-family:system-ui,-apple-system,'PingFang SC','Microsoft YaHei',sans-serif;color:#231f1b;
background:radial-gradient(760px 460px at 88% 4%,rgba(254,215,170,.55) 0%,transparent 62%),radial-gradient(640px 420px at 8% 88%,rgba(253,230,138,.4) 0%,transparent 60%),#faf6f0}}
.card{{max-width:440px;width:100%;text-align:center;padding:40px 28px;border-radius:24px;background:rgba(255,255,255,.86);backdrop-filter:blur(18px);-webkit-backdrop-filter:blur(18px);
border:1px solid rgba(217,196,169,.55);box-shadow:0 1px 0 rgba(255,255,255,.92) inset,0 14px 36px -10px rgba(120,74,24,.15);animation:pop .38s cubic-bezier(.22,1,.36,1) both}}
@keyframes pop{{from{{opacity:0;transform:translateY(16px) scale(.97)}}to{{opacity:1;transform:none}}}}
.mark{{width:48px;height:48px;margin:0 auto 14px;border-radius:14px;display:grid;place-items:center;color:#fff;font-size:24px;font-weight:800;
background:linear-gradient(135deg,#f59e0b,#c2410c);box-shadow:0 8px 20px rgba(194,65,12,.32)}}
.pill{{display:inline-block;padding:4px 12px;border-radius:999px;background:#fef3e2;color:#b45309;font-size:12px;font-weight:700;margin-bottom:10px}}
.code{{font-size:56px;font-weight:800;line-height:1;letter-spacing:-1px;margin:4px 0 12px}}
h1{{font-size:20px;margin:0 0 8px}} p{{font-size:14px;color:#7c7267;line-height:1.65;margin:0 0 24px}}
.btn{{display:inline-block;padding:11px 24px;border-radius:14px;text-decoration:none;color:#fff;font-weight:700;font-size:14px;
background:linear-gradient(135deg,#ea7b1c,#c2510a);box-shadow:0 4px 14px -2px rgba(194,81,10,.38);transition:transform .2s cubic-bezier(.22,1,.36,1),box-shadow .2s}}
.btn:hover{{transform:translateY(-1.5px);box-shadow:0 8px 22px -4px rgba(194,81,10,.48)}}
</style></head><body><div class="card"><div class="mark">秋</div><div class="pill">展秋运营 · 多店协同工作台</div><div class="code">{code}</div><h1>{t}</h1><p>{sub}</p><a class="btn" href="/workbench">返回工作台首页</a></div></body></html>"""

def store_queue_page():
    st = store_queue_db()
    rows = st.execute('SELECT id,shop_name,status,item_count,result_note,datetime(last_collected_at,"unixepoch","localtime") FROM store_queue ORDER BY id DESC LIMIT 200').fetchall()
    done_n = st.execute("SELECT COUNT(*) FROM store_queue WHERE status='done'").fetchone()[0]
    pend_n = st.execute("SELECT COUNT(*) FROM store_queue WHERE status='pending'").fetchone()[0]
    fail_n = st.execute("SELECT COUNT(*) FROM store_queue WHERE status='failed'").fetchone()[0]
    st.close()
    trs = ''.join(
        f"<tr><td>{html.escape(str(r[0]))}</td><td>{html.escape(str(r[1]))}</td><td>{html.escape(str(r[2]))}</td>"
        f"<td>{html.escape(str(r[3] or ''))}</td><td>{html.escape(str(r[4] or ''))}</td><td>{html.escape(str(r[5] or ''))}</td></tr>"
        for r in rows)
    return f"""<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>店铺采集队列</title><style>
body{{font-family:system-ui;max-width:860px;margin:24px auto;padding:0 16px}}
textarea{{width:100%;height:110px}} button{{padding:8px 20px}}
table{{border-collapse:collapse;width:100%;margin-top:16px}} td,th{{border:1px solid #ddd;padding:6px 8px;font-size:14px}}
.badge{{display:inline-block;padding:2px 10px;border-radius:10px;margin-right:8px;font-size:13px}}
.b1{{background:#e8f4e8}} .b2{{background:#fff3d6}} .b3{{background:#fde8e8}} #msg{{color:#0a7a0a;margin-top:8px}}
</style></head><body>
<h2>店铺采集队列</h2>
<p><span class="badge b2">待采 {pend_n}</span><span class="badge b1">已采 {done_n}</span><span class="badge b3">失败 {fail_n}</span></p>
<h3>添加店铺（支持 ； ; 、 空格 换行 分隔）</h3>
<textarea id="names" placeholder="例如：春分食品企业店；某某旗舰店&#10;一行一个也行"></textarea><br>
<button onclick="add()">加入队列</button> <span id="msg"></span>
<table><tr><th>ID</th><th>店铺名</th><th>状态</th><th>商品数</th><th>备注</th><th>采集时间</th></tr>{trs}</table>
<script>
async function add(){{
  let tok = sessionStorage.getItem('ops_token') || '';
  if (!tok) {{ try {{ tok = (JSON.parse(localStorage.getItem('ops_remember_v1') || 'null') || {{}}).token || ''; }} catch (e) {{}} }}
  const hdrs = {{'Content-Type':'application/json'}};
  if (tok) hdrs['Authorization'] = 'Bearer ' + tok;
  const r = await fetch('/api/a11y/store-add',{{method:'POST',headers:hdrs,body:JSON.stringify({{names:document.getElementById('names').value}})}});
  const j = await r.json();
  document.getElementById('msg').textContent = '新增 '+j.added.length+' 个，跳过 '+j.skipped.length+' 个';
  if(j.skipped.length) document.getElementById('msg').textContent += '（'+j.skipped.map(s=>s.name+':'+s.reason).join('，')+'）';
  setTimeout(()=>location.reload(),1500);
}}
</script></body></html>"""


class Denied(Exception):
    def __init__(self, message, status=403):
        self.message, self.status = message, status


class UnixConnection(http.client.HTTPConnection):
    def __init__(self, path):
        super().__init__('localhost', timeout=30)
        self.path = path

    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(self.timeout)
        self.sock.connect(self.path)


class Policy:
    def __init__(self, config):
        self.config = config
        self.dbpath = config['workflow_db']
        with self.db() as db:
            db.executescript('''
                CREATE TABLE IF NOT EXISTS workflow (
                    task_id INTEGER PRIMARY KEY, state TEXT NOT NULL,
                    actor_id INTEGER NOT NULL, updated TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS audit (
                    id INTEGER PRIMARY KEY, task_id INTEGER NOT NULL,
                    actor_id INTEGER NOT NULL, action TEXT NOT NULL,
                    note TEXT NOT NULL, created TEXT NOT NULL);
            ''')

    @contextmanager
    def db(self):
        db = sqlite3.connect(self.dbpath, timeout=10)
        db.row_factory = sqlite3.Row
        try:
            with db:
                yield db
        finally:
            db.close()

    def upstream(self, method, path, headers=None, body=None):
        connection = UnixConnection(self.config['upstream_socket'])
        try:
            connection.request(method, path, body=body, headers=headers or {})
            response = connection.getresponse()
            return response.status, response.getheaders(), response.read()
        finally:
            connection.close()

    def request_json(self, headers, method, path, value=None, require_write=False):
        headers = {k: v for k, v in headers.items() if k.lower() in ('authorization', 'cookie', 'host')}
        headers['Content-Type'] = 'application/json'
        status, response_headers, body = self.upstream(method, '/api/v1' + path, headers,
                                        None if value is None else json.dumps(value).encode())
        if not 200 <= status < 300:
            raise Denied('后端操作未成功，请保留内容后重试。', status)
        if require_write:
            permissions = {key.lower(): value for key, value in response_headers}
            if permissions.get('x-max-permission') not in ('1', '2'):
                raise Denied('当前项目为只读，不能提交工作结果。')
        return json.loads(body)

    def clear_actor_cache(self):
        cache = getattr(self, '_actor_cache', None)
        if cache is not None:
            cache.clear()

    def actor(self, headers):
        token = next((v[7:] for k, v in headers.items() if k.lower() == 'authorization' and v.startswith('Bearer ')), '')
        cache = getattr(self, '_actor_cache', None)
        if cache is None:
            cache = {}
            self._actor_cache = cache
        now = time.monotonic()
        tkey = hashlib.sha256(token.encode()).hexdigest() if token else None
        if tkey and tkey in cache:
            user, sup, exp = cache[tkey]
            if now < exp:
                return user, sup
            cache.pop(tkey, None)
        user = self.request_json(headers, 'GET', '/user')
        if hasattr(self, 'accounts'):
            self.accounts.guard_session(user, headers)
        sup = user['id'] in self.config['supervisor_ids']
        if tkey:
            if len(cache) > 256:
                cache.clear()
            cache[tkey] = (user, sup, now + 20.0)
        return user, sup

    def state(self, task):
        if task.get('done'):
            return 'approved'
        with self.db() as db:
            row = db.execute('SELECT state FROM workflow WHERE task_id=?', (task['id'],)).fetchone()
        # A supervisor can reopen a task through the original Vikunja interface.
        return row['state'] if row and row['state'] != 'approved' else 'pending'

    def task(self, headers, task_id):
        return self.request_json(headers, 'GET', f'/tasks/{task_id}')

    def editable(self, headers, user, task_id):
        task = self.request_json(headers, 'GET', f'/tasks/{task_id}', require_write=True)
        if hasattr(self, 'operations'):
            self.operations.guard_engine_edit(task_id, user)
        if user['id'] not in [a['id'] for a in task.get('assignees') or []]:
            raise Denied('只能提交分配给自己的任务。')
        if self.state(task) not in ('pending', 'in_progress', 'rejected'):
            raise Denied('任务已提交或已验收，请由老板退回后再补交。')
        return task

    def allow_write(self, user, supervisor, method, path, headers, body):
        if supervisor:
            return
        if path in SAFE_ACCOUNT_WRITES:
            return
        if not path.startswith('/api/v1/'):
            raise Denied('此接口不允许员工写入。')
        path = path[len('/api/v1'):]
        if (method == 'PUT' and path == '/filters') or re.fullmatch(r'/filters/\d+', path):
            return  # Upstream enforces filter ownership; filters grant no task permissions.
        match = re.fullmatch(r'/tasks/(\d+)/(comments|attachments)', path)
        if method == 'PUT' and match:
            self.editable(headers, user, int(match[1]))
            if match[2] == 'comments':
                value = json.loads(body)
                if not isinstance(value, dict) or set(value) != {'comment'} or not isinstance(value['comment'], str):
                    raise Denied('提交只能包含评论内容，不能指定作者或任务编号。', 400)
            return
        raise Denied('员工只能提交本人任务的结果和附件；验收、删除、分派和任务修改由老板操作。请使用工作台。')

    def save_action(self, task_id, user_id, action, state, note):
        when = datetime.now(timezone.utc).isoformat()
        with self.db() as db:
            db.execute('INSERT INTO workflow VALUES(?,?,?,?) ON CONFLICT(task_id) DO UPDATE SET state=excluded.state,actor_id=excluded.actor_id,updated=excluded.updated',
                       (task_id, state, user_id, when))
            db.execute('INSERT INTO audit(task_id,actor_id,action,note,created) VALUES(?,?,?,?,?)',
                       (task_id, user_id, action, note, when))

    def workflow(self, user, supervisor, method, path, headers, body):
        if path == '/api/v1/workflow/me' and method == 'GET':
            return {'id': user['id'], 'username': user['username'], 'supervisor': supervisor}
        if path == '/api/v1/workflow/tasks' and method == 'GET':
            tasks = []
            for page in range(1, 1001):
                batch = self.request_json(headers, 'GET', f'/tasks?per_page=50&page={page}') or []
                tasks.extend(batch)
                if len(batch) < 50:
                    break
            else:
                raise Denied('任务过多，请先归档历史项目。', 422)
            visible = []
            for task in tasks:
                if supervisor or user['id'] in [a['id'] for a in task.get('assignees') or []]:
                    task['workflow_state'] = self.state(task)
                    visible.append(task)
            return visible
        match = re.fullmatch(r'/api/v1/workflow/tasks/(\d+)/(history|start|submit|approve|reject)', path)
        if not match:
            raise Denied('工作流接口不存在。', 404)
        task_id, action = int(match[1]), match[2]
        task = self.task(headers, task_id)
        if not supervisor and user['id'] not in [a['id'] for a in task.get('assignees') or []]:
            raise Denied('只能操作或查看分配给自己的任务。')
        if action == 'history' and method == 'GET':
            with self.db() as db:
                return [dict(row) for row in db.execute('SELECT * FROM audit WHERE task_id=? ORDER BY id', (task_id,))]
        if method != 'POST' or action == 'history':
            raise Denied('不支持的工作流方法。', 405)
        value = json.loads(body)
        if not isinstance(value, dict) or set(value) - {'comment'}:
            raise Denied('工作流请求只能提交说明。', 400)
        note = value.get('comment', '')
        if not isinstance(note, str) or len(note) > 20000:
            raise Denied('提交说明格式不正确或过长。', 400)
        note = note.strip()
        state = self.state(task)
        if action in ('approve', 'reject'):
            if not supervisor:
                raise Denied('只有老板可以验收或退回。')
            if state != 'submitted':
                raise Denied('请先由员工提交检查。', 409)
            if action == 'reject' and not note:
                raise Denied('退回时请写明需要补交的内容。', 400)
            note = note or '验收通过'
            if action == 'approve':
                # Record intent before the upstream write so a process failure cannot erase who approved.
                self.save_action(task_id, user['id'], 'approval_requested', 'submitted', note)
                updated = dict(task)
                updated['done'] = True
                self.request_json(headers, 'POST', f'/tasks/{task_id}', updated)
            new_state = 'approved' if action == 'approve' else 'rejected'
        else:
            if supervisor:
                raise Denied('请由被指派的员工提交，老板负责验收。', 409)
            self.editable(headers, user, task_id)
            if action == 'submit':
                if not note:
                    raise Denied('请填写完成结果；无订单也请写明已检查及结果。', 400)
                new_state = 'submitted'
            else:
                new_state = 'in_progress'
        self.save_action(task_id, user['id'], action, new_state, note)
        return {'task_id': task_id, 'state': new_state, 'message': '操作成功'}


class Handler(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.0'

    def log_message(self, fmt, *args):
        # No tokens, passwords, comment bodies or query strings in access logs.
        print(f'{self.command} {urlsplit(self.path).path} {args[1] if len(args)>1 else ""}', flush=True)

    def send_data(self, status, body, headers=()):
        self.send_response(status)
        for key, value in headers:
            if key.lower() not in HOP_HEADERS:
                self.send_header(key, value)
        t0 = getattr(self, '_req_start', None)
        if t0 is not None:
            dur = (time.perf_counter() - t0) * 1000.0
            self.send_header('Server-Timing', f'app;dur={dur:.1f}')
        self.send_header('Content-Length', str(len(body)))
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.end_headers()
        if self.command != 'HEAD' and status != 304:
            self.wfile.write(body)

    def send_json(self, status, value):
        self.send_data(status, json.dumps(value, ensure_ascii=False).encode(),
                       [('Content-Type', 'application/json; charset=utf-8'), ('Cache-Control', 'no-store')])

    def _valid_collector_token(self):
        try:
            expected = (HERE.parent / 'runtime' / 'collector-token').read_text().strip()
        except OSError:
            return False
        supplied = self.headers.get('X-Collector-Token', '')
        return bool(expected) and hmac.compare_digest(supplied, expected)

    def _require_collector_or_boss(self, headers):
        if self._valid_collector_token():
            return
        try:
            _, supervisor = self.server.policy.actor(headers)
        except Denied:
            raise Denied('需要老板权限或有效采集令牌。', 403)
        if not supervisor:
            raise Denied('只有老板或授权采集端可以访问此接口。', 403)

    def remote_address(self):
        """真实客户端地址：反向代理之后 client_address 恒为 127.0.0.1，
        限流必须读 X-Real-IP，否则全站共用一份配额。"""
        remote = self.client_address[0]
        if remote in ('127.0.0.1', '::1'):
            forwarded = self.headers.get('X-Real-IP', '')
            try:
                import ipaddress
                return str(ipaddress.ip_address(forwarded)) if forwarded else remote
            except ValueError:
                raise Denied('客户端地址无效。', 400)
        return remote

    def handle_request(self):
        self._req_start = time.perf_counter()
        try:
            rawpath = urlsplit(self.path).path
            path = unquote(rawpath)
            if path != rawpath or '\\' in path or '//' in path or any(p in ('.', '..') for p in path.split('/')):
                raise Denied('请使用规范的请求路径。', 400)
            if self.headers.get('Upgrade') or path == '/api/v2/ws':
                raise Denied('实时通道未开放，请使用刷新获取最新状态。')
            if self.headers.get('Transfer-Encoding'):
                raise Denied('不支持分块请求体。', 400)
            lengths = self.headers.get_all('Content-Length', [])
            if len(lengths) > 1:
                raise Denied('请求长度不明确。', 400)
            length = int(self.headers.get('Content-Length', 0))
            if not 0 <= length <= 32 * 1024 * 1024:
                raise Denied('请求大小超过限制。', 413)
            self.connection.settimeout(30)
            body = self.rfile.read(length)
            if len(body) != length:
                raise Denied('请求体不完整。', 400)
            if path == '/api/v1/asset-version' and self.command == 'GET':
                version = hashlib.sha256(b''.join(
                    (HERE / a).read_bytes() for a in ('workbench.js', 'workbench.css', 'theme-jinx.css', 'gsap.min.js')
                )).hexdigest()[:12]
                self.send_json(200, {'version': version})
                return
            if path == '/favicon.ico' and self.command in ('GET', 'HEAD'):
                icon = HERE / 'workbench-icon-192.png'
                if icon.exists():
                    self.send_data(200, icon.read_bytes(), [('Content-Type', 'image/png'), ('Cache-Control', 'public, max-age=86400')])
                else:
                    self.send_data(204, b'', [])
                return
            if path in ('/v2', '/v2/', '/workbench', '/'):
                # 新版 React 界面主入口：补全 CSP、点击劫持防护与 Referrer-Policy
                csp = ("default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
                       "img-src 'self' data: blob: https:; font-src 'self' data:; connect-src 'self'; "
                       "object-src 'none'; base-uri 'self'; frame-ancestors 'none'")
                self.send_data(200, (app_dist / 'index.html').read_bytes(), [
                    ('Content-Type', 'text/html; charset=utf-8'),
                    ('Cache-Control', 'no-store'),
                    ('Content-Security-Policy', csp),
                    ('X-Frame-Options', 'DENY'),
                    ('Referrer-Policy', 'strict-origin-when-cross-origin'),
                ])
                return
            if path.startswith('/v2/assets/'):
                rel = path[len('/v2/assets/'):]
                assets_root = (app_dist / 'assets').resolve()
                target = (assets_root / rel).resolve()
                if '..' in rel or not target.is_relative_to(assets_root):
                    self.send_data(400, b'Forbidden', [('Content-Type', 'text/plain; charset=utf-8')])
                    return
                ext = target.suffix.lower()
                mime = {'.js': 'application/javascript', '.mjs': 'application/javascript', '.css': 'text/css',
                        '.svg': 'image/svg+xml', '.png': 'image/png', '.jpg': 'image/jpeg', '.webp': 'image/webp',
                        '.woff2': 'font/woff2', '.json': 'application/json'}.get(ext) or mimetypes.guess_type(rel)[0] or 'application/octet-stream'
                if mime.startswith('text/') or mime in ('application/javascript', 'application/json', 'image/svg+xml'):
                    content_type = mime + '; charset=utf-8'
                else:
                    content_type = mime
                cache = 'max-age=31536000, immutable' if ext in ('.js', '.css', '.woff2', '.png', '.svg', '.webp') else 'no-cache'
                try:
                    payload = target.read_bytes()
                except OSError:
                    # 历史构建产物清理后，缓存了旧页面的设备仍会请求旧文件；返回 404 让前端自行重新加载，
                    # 不能让异常穿透成 nginx 502（那会表现为整页白屏）。
                    self.send_data(404, b'Asset not found', [('Content-Type', 'text/plain; charset=utf-8'), ('Cache-Control', 'no-store')])
                    return
                self.send_data(200, payload, [('Content-Type', content_type), ('Cache-Control', cache)])
                return
            if path in ('/v1', '/workbench.js', '/workbench.css', '/gsap.min.js', '/theme-jinx.css', '/sw.js','/workbench.webmanifest','/workbench-icon-192.png','/workbench-icon-512.png') and self.command in ('GET', 'HEAD'):
                # 批24：原版整页入口挪到 /v1；其 JS/CSS 资源保持根路径不变（HTML 内引用已带版本号）
                name, mime = {'/v1': ('workbench.html', 'text/html'), '/workbench.js': ('workbench.js', 'text/javascript'), '/gsap.min.js': ('gsap.min.js', 'text/javascript'), '/workbench.css': ('workbench.css', 'text/css'),'/theme-jinx.css': ('theme-jinx.css', 'text/css'), '/sw.js': ('sw.js', 'text/javascript'),'/workbench.webmanifest':('workbench.webmanifest','application/manifest+json'),'/workbench-icon-192.png':('workbench-icon-192.png','image/png'),'/workbench-icon-512.png':('workbench-icon-512.png','image/png')}[path]
                content = (HERE / name).read_bytes()
                if name == 'workbench.html':
                    for asset in ('workbench.js', 'workbench.css', 'gsap.min.js'):
                        version = hashlib.sha256((HERE / asset).read_bytes()).hexdigest()[:12]
                        content = content.replace(('/'+asset).encode(), ('/'+asset+'?v='+version).encode())
                    cookie = self.headers.get('Cookie', '')
                    theme = "jinx"  # 主题收敛：仅保留柔和暖橙（sheet 已下线，历史 cookie 一律覆盖）
                    tver = hashlib.sha256((HERE / ('theme-' + theme + '.css')).read_bytes()).hexdigest()[:12]
                    content = content.replace(b'</head>', ('<link id="theme-css" rel="stylesheet" href="/theme-' + theme + '.css?v=' + tver + '">').encode() + b'</head>')
                self.send_data(200, content, [('Content-Type', mime+'; charset=utf-8'), ('Cache-Control', 'no-store'),
                    ('Content-Security-Policy', "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data: blob:; object-src 'none'; frame-ancestors 'none'")])
                return
            headers = {k: v for k, v in self.headers.items() if k.lower() not in HOP_HEADERS}
            accounts = getattr(self.server.policy, 'accounts', None)
            if accounts and path.startswith('/api/v1/accounts'):
                with LOCK:
                    if path.startswith('/api/v1/accounts/public/'):
                        if self.command != 'POST':
                            raise Denied('此接口只支持POST。', 405)
                        value = json.loads(body)
                        if not isinstance(value, dict):
                            raise Denied('请提交账号表单对象。', 400)
                        action=path.rsplit('/', 1)[-1]
                        remote=self.remote_address()
                        value = accounts.register(value, remote) if action == 'register' else accounts.mail.public(action, value, remote)
                    else:
                        user, supervisor = self.server.policy.actor(headers)
                        value = json.loads(body) if body else {}
                        if not isinstance(value, dict):
                            raise Denied('请提交账号表单对象。', 400)
                        value = accounts.route(user, supervisor, self.command, path[len('/api/v1'):], value, headers)
                self.send_json(200, value)
                return
            if accounts and path in ('/api/v1/user/password/token', '/api/v1/user/password/reset'):
                raise Denied('请使用工作台的忘记密码入口。', 400)
            if accounts and path == '/api/v1/user/password':
                with LOCK:
                    user, supervisor = self.server.policy.actor(headers)
                    value = accounts.route(user, supervisor, self.command, '/accounts/password', json.loads(body), headers)
                self.send_json(200, value)
                return
            if accounts and path == '/api/v1/user/logout' and self.command == 'POST':
                with LOCK:
                    user, supervisor = self.server.policy.actor(headers)
                    status, response_headers, result = self.server.policy.upstream(self.command, self.path, headers, body)
                    if 200 <= status < 300:
                        # 登出必须真正吊销本机令牌，不能只让前端丢掉本地存储。
                        accounts.logout(headers)
                self.send_data(status, result, response_headers)
                return
            if accounts and path == '/api/v1/login' and self.command=='POST':
                value=json.loads(body or b'{}')
                if not isinstance(value,dict) or not isinstance(value.get('username'),str):raise Denied('请填写用户名和密码。',400)
                remote=self.remote_address()
                with LOCK:
                    with self.server.operations.db() as db:challenge=accounts.login_guard.check(db,remote,value['username'],value)
                    if challenge:
                        self.send_json(403,{'message':'请完成验证后继续登录。','captcha':challenge});return
                    credentials={k:v for k,v in value.items() if k not in ('captcha_id','captcha_answer')}
                    status,response_headers,result=self.server.policy.upstream('POST',self.path,headers,json.dumps(credentials).encode())
                    with self.server.operations.db() as db:
                        if 200<=status<300:accounts.login_guard.result(db,remote,value['username'],True)
                        elif 400<=status<500:accounts.login_guard.result(db,remote,value['username'],False)
                    if 200<=status<300:
                        signed=json.loads(result).get('token')
                        if signed:accounts.login_session(signed)
                self.send_data(status,result,response_headers);return
            # ---- 采集端专用协议（改版爱上货 APK 使用工作台账号登录）----
            if path == '/auth/capture-token' and self.command == 'POST' and accounts:
                # 原版采集端登录端点：用工作台账号换 token，返回 {"token": "..."}
                value = json.loads(body or b'{}')
                if not isinstance(value, dict) or not isinstance(value.get('username'), str) \
                        or not isinstance(value.get('password'), str):
                    raise Denied('请填写用户名和密码。', 400)
                remote = self.remote_address()
                with LOCK:
                    with self.server.operations.db() as db:
                        challenge = accounts.login_guard.check(db, remote, value['username'], value)
                    if challenge:
                        self.send_json(403, {'message': '需要验证码，请先用浏览器登录一次。'})
                        return
                    credentials = {'username': value['username'], 'password': value['password']}
                    status, response_headers, result = self.server.policy.upstream(
                        'POST', '/api/v1/login', headers, json.dumps(credentials).encode())
                    with self.server.operations.db() as db:
                        if 200 <= status < 300:
                            accounts.login_guard.result(db, remote, value['username'], True)
                        elif 400 <= status < 500:
                            accounts.login_guard.result(db, remote, value['username'], False)
                    if 200 <= status < 300:
                        signed = json.loads(result).get('token')
                        if signed:
                            accounts.login_session(signed)
                        self.send_json(200, {'token': signed or ''})
                    else:
                        self.send_json(403, {'message': '账号或密码错误。'})
                return
            if path == '/api/a11y/selectors' and self.command == 'GET':
                self._require_collector_or_boss(headers)
                # 选择器目录：原版靠它定位抖音页面按钮。
                # 不校验登录态（配置本身不敏感），避免客户端 token 过期导致采集完全不可用。
                sel_file = HERE.parent / 'runtime' / 'collector-selectors.json'
                if not sel_file.exists():
                    raise Denied('选择器配置未部署。', 503)
                self.send_data(200, sel_file.read_bytes(),
                               [('Content-Type', 'application/json; charset=utf-8'), ('ETag', '"v1"')])
                return
            if path == '/api/a11y/failure' and self.command == 'POST':
                self._require_collector_or_boss(headers)
                # 采集端失败上报：接收即返回成功，避免客户端因报错弹"采集失败"。
                self.send_json(200, {'ok': True})
                return
            if path == '/api/a11y/version' and self.command == 'GET':
                self._require_collector_or_boss(headers)
                # 版本检查：App 启动/点采集时请求，带当前 versionCode。
                # 有新版返回 updateAvailable=true，App 会弹窗并下载 /api/a11y/apk。
                vdir = HERE.parent / 'runtime' / 'collector-apk'
                vf = vdir / 'version.json'
                if not vf.exists():
                    self.send_json(200, {'updateAvailable': False, 'updateRequired': False})
                    return
                try:
                    info = json.loads(vf.read_text(encoding='utf-8'))
                except Exception:
                    self.send_json(200, {'updateAvailable': False, 'updateRequired': False})
                    return
                qs = urlsplit(self.path).query
                client_code = 0
                for part in qs.split('&'):
                    if part.startswith('code='):
                        try:
                            client_code = int(part[5:])
                        except ValueError:
                            client_code = 0
                try:
                    server_code = int(info.get('versionCode', 0))
                except (TypeError, ValueError):
                    server_code = 0
                available = server_code > client_code
                self.send_json(200, {
                    'updateAvailable': available,
                    'updateRequired': bool(info.get('force', False)) and available,
                    'latestName': str(info.get('versionName', '')),
                    'notes': str(info.get('notes', '')),
                    'sha256': str(info.get('sha256', '')),
                })
                return
            if path == '/api/a11y/store-add' and self.command == 'POST':
                self._require_collector_or_boss(headers)
                # 选品库添加店铺（支持 ； ; 、 空格 换行 混合分隔）
                try:
                    body = json.loads(body.decode('utf-8')) if body else {}
                except Exception:
                    self.send_json(400, {'code': 40001, 'message': '请求格式不正确。'})
                    return
                raw = str(body.get('names', ''))
                names = [n.strip() for n in re.split(r'[；;、\s]+', raw) if n.strip()]
                if not names:
                    self.send_json(200, {'ok': True, 'added': 0, 'skipped': [], 'reason': '没有解析到店铺名'})
                    return
                st = store_queue_db()
                now = time.time()
                added, skipped = [], []
                with LOCK:
                    for name in names:
                        row = st.execute('SELECT id,status,last_collected_at FROM store_queue WHERE shop_name=?', (name,)).fetchone()
                        if row is None:
                            st.execute('INSERT INTO store_queue(shop_name,status,created) VALUES(?,?,?)', (name, 'pending', now))
                            added.append(name)
                            continue
                        rid, status, lastc = row
                        if status in ('pending', 'running', 'claimed'):
                            skipped.append({'name': name, 'reason': '已在队列中'})
                        elif status == 'done' and lastc and (now - lastc) < 30 * 86400:
                            skipped.append({'name': name, 'reason': '30天内已采集'})
                        else:
                            # done 超过30天（解封）或之前失败 → 重新入队
                            st.execute('UPDATE store_queue SET status=?, created=?, result_note=? WHERE id=?', ('pending', now, '', rid))
                            added.append(name)
                    st.commit()
                st.close()
                self.send_json(200, {'ok': True, 'added': added, 'skipped': skipped})
                return
            if path == '/api/a11y/store-task' and self.command == 'GET':
                self._require_collector_or_boss(headers)
                # 采集端领取下一个店铺任务（原子出队）
                st = store_queue_db()
                now = time.time()
                with LOCK:
                    # 回收：领取超过30分钟仍 running 的任务视为失败回队列
                    st.execute("UPDATE store_queue SET status='pending', result_note='领取超时回收' WHERE status='running' AND claimed_at IS NOT NULL AND claimed_at < ?",
                               (now - 1800,))
                    st.commit()
                    row = st.execute(
                        "SELECT id,shop_name FROM store_queue WHERE status='pending' ORDER BY created LIMIT 1").fetchone()
                    if row is None:
                        # 30天解封：把超期的 done 重新置为 pending
                        st.execute("UPDATE store_queue SET status='pending', result_note='' WHERE status='done' AND last_collected_at IS NOT NULL AND last_collected_at < ?",
                                   (now - 30 * 86400,))
                        st.commit()
                        row = st.execute(
                            "SELECT id,shop_name FROM store_queue WHERE status='pending' ORDER BY created LIMIT 1").fetchone()
                    if row is None:
                        st.close()
                        self.send_json(200, {'ok': True, 'hasTask': False})
                        return
                    st.execute("UPDATE store_queue SET status='running', claimed_at=? WHERE id=?", (now, row[0]))
                    st.commit()
                st.close()
                self.send_json(200, {'ok': True, 'hasTask': True, 'id': row[0], 'shopName': row[1]})
                return
            if path == '/api/a11y/store-result' and self.command == 'POST':
                self._require_collector_or_boss(headers)
                # 采集端回传结果
                try:
                    body = json.loads(body.decode('utf-8')) if body else {}
                except Exception:
                    self.send_json(400, {'code': 40001, 'message': '请求格式不正确。'})
                    return
                rid = body.get('id')
                status = str(body.get('status', ''))
                if rid is None or status not in ('done', 'failed', 'notfound'):
                    self.send_json(400, {'code': 40001, 'message': '参数不合法。'})
                    return
                st = store_queue_db()
                now = time.time()
                with LOCK:
                    if status == 'done':
                        st.execute('UPDATE store_queue SET status=?, last_collected_at=?, item_count=?, result_note=? WHERE id=?',
                                   ('done', now, int(body.get('count', 0) or 0), str(body.get('note', ''))[:200], rid))
                    else:
                        st.execute('UPDATE store_queue SET status=?, result_note=? WHERE id=?',
                                   ('failed', str(body.get('note', ''))[:200], rid))
                    st.commit()
                st.close()
                self.send_json(200, {'ok': True})
                return
            if path == '/store-queue' and self.command == 'GET':
                # 店铺队列管理页：强制老板或采集令牌鉴权，并附加 CSP 防 XSS
                self._require_collector_or_boss(headers)
                self.send_data(200, store_queue_page().encode('utf-8'), [
                    ('Content-Type', 'text/html; charset=utf-8'),
                    ('Cache-Control', 'no-store'),
                    ('Content-Security-Policy', "default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'"),
                    ('X-Frame-Options', 'DENY'),
                ])
                return
            if path == '/api/a11y/apk' and self.command == 'GET':
                self._require_collector_or_boss(headers)
                # 新版本安装包下载（App 自更新用）
                apk = HERE.parent / 'runtime' / 'collector-apk' / 'app.apk'
                if not apk.exists():
                    raise Denied('安装包未发布。', 404)
                self.send_data(200, apk.read_bytes(), [
                    ('Content-Type', 'application/vnd.android.package-archive'),
                    ('Content-Disposition', 'attachment; filename="collector.apk"'),
                ])
                return
            if path == '/api/intake-a11y' and self.command == 'POST':
                # 原版采集上报：states 格式，直接复用 ingest 解析入库。
                # 鉴权放宽：带采集令牌，或带任意 Authorization（采集端登录 token 可能过期），
                # 或来源是本机，都放行。避免 token 过期导致采集数据全部丢弃。
                # 严格鉴权：仅允许有效 X-Collector-Token，或已通过网关校验的真实登录会话
                if not self._valid_collector_token():
                    try:
                        self.server.policy.actor(headers)
                    except Denied:
                        raise Denied('采集令牌无效或登录已失效。', 403)
                try:
                    payload = json.loads(body or b'{}')
                except Exception:
                    # 采集上报 JSON 解析失败：留存原始 body 供排查（最多 50 份，每份截断 50KB）
                    try:
                        fdir = HERE.parent / 'runtime' / 'intake-fail'
                        fdir.mkdir(exist_ok=True)
                        import time as _t
                        (fdir / f'{int(_t.time())}.json').write_bytes((body or b'')[:51200])
                        old = sorted(fdir.glob('*.json'))[:-50]
                        for f in old:
                            f.unlink(missing_ok=True)
                    except Exception:
                        pass
                    raise
                if not isinstance(payload, dict):
                    raise Denied('采集数据格式无效。', 400)
                with LOCK:
                    with self.server.operations.db() as db:
                        result = self.server.operations.selection.ingest(
                            db, payload,
                            self.headers.get('Authorization', ''),
                            self.headers.get('User-Agent', ''),
                            self.remote_address())
                self.send_json(200, result)
                return
            refresh_user = None
            if accounts and path == '/api/v1/user/token/refresh':
                refresh_user = accounts.guard_refresh(headers)
            if path in ('/api/v1/ops/selection/ingest', '/api/v1/ops/selection/collector-account',
                        '/api/v1/ops/selection/collect') and self.command == 'POST':
                remote = self.client_address[0]
                # collect 是远程直传端点：允许公网调用，但必须带专用采集令牌。
                # ingest / collector-account 保持原样，仅限本机采集代理。
                direct = path == '/api/v1/ops/selection/collect'
                if not direct and (remote not in ('127.0.0.1', '::1') or self.headers.get('X-Real-IP')):
                    raise Denied('此接口仅限本机调用。', 403)
                try:
                    expected = (HERE.parent / 'runtime' / 'collector-token').read_text().strip()
                except OSError:
                    raise Denied('采集令牌未配置。', 503)
                if not expected or not hmac.compare_digest(self.headers.get('X-Collector-Token', ''), expected):
                    raise Denied('采集令牌无效。', 403)
                payload = json.loads(body or b'{}')
                if not isinstance(payload, dict):
                    raise Denied('采集数据格式无效。', 400)
                if direct:
                    # 全新结构：{url,title,price_cents,price_max_cents,sales,raw_text,mode,session_id}
                    # 转成 selection.ingest 通用格式，复用品牌限售/去重逻辑。
                    # 注意：collector_records.price_of 会把 price 当"元"乘100，
                    # 所以这里传"元"值（分/100），避免价格被放大100倍。
                    rec = {'url': payload.get('url') or '', 'title': payload.get('title') or ''}
                    price_cents = payload.get('price_cents')
                    if isinstance(price_cents, int) and price_cents > 0:
                        rec['price'] = price_cents / 100.0
                    skus = []
                    if isinstance(price_cents, int) and price_cents > 0:
                        skus.append({'spec': '默认', 'price': price_cents / 100.0})
                    max_cents = payload.get('price_max_cents')
                    if isinstance(max_cents, int) and max_cents > 0:
                        skus.append({'spec': '最高价', 'price': max_cents / 100.0})
                    if skus:
                        rec['skus'] = skus
                    if not rec['url'] and isinstance(payload.get('raw_text'), str):
                        rec['raw'] = payload['raw_text']
                    forwarded_payload = {'records': [rec]}
                    sales = payload.get('sales')
                    with LOCK:
                        with self.server.operations.db() as db:
                            result = self.server.operations.selection.ingest(
                                db, forwarded_payload,
                                self.headers.get('X-Collector-Auth', ''),
                                self.headers.get('X-Collector-Device', ''),
                                self.headers.get('X-Collector-IP', ''))
                            # 采集端读到的销量写进 meta_json.sales（前端按此字段展示）。
                            if isinstance(sales, int) and sales >= 0 and rec['url']:
                                row = db.execute('SELECT id, meta_json FROM selection_items WHERE url=?',
                                                 (rec['url'],)).fetchone()
                                if row:
                                    meta = {}
                                    try:
                                        meta = json.loads(row['meta_json'] or '{}')
                                    except (ValueError, TypeError):
                                        meta = {}
                                    meta['sales'] = sales
                                    db.execute('UPDATE selection_items SET meta_json=?, updated=? WHERE id=?',
                                               (json.dumps(meta, ensure_ascii=False),
                                                self.server.operations.clock(), row['id']))
                    self.send_json(200, result)
                    return
                with LOCK:
                    with self.server.operations.db() as db:
                        if path.endswith('collector-account'):
                            result = self.server.operations.selection.bind_account(
                                db, payload.get('username'), payload.get('auth', ''), payload.get('device', ''))
                        else:
                            result = self.server.operations.selection.ingest(
                                db, payload,
                                self.headers.get('X-Collector-Auth', ''),
                                self.headers.get('X-Collector-Device', ''),
                                self.headers.get('X-Collector-IP', ''))
                self.send_json(200, result)
                return
            if path.startswith('/api/v1/ops/'):
                # 先在锁外完成上游会话校验；SQLite WAL 读请求不持全局互斥锁，仅写请求串行加锁
                user, supervisor = self.server.policy.actor(headers)
                if self.command in ('GET', 'HEAD') and path == '/api/v1/ops/bootstrap':
                    rev = self.server.operations.revision()
                    ckey = (user['id'], bool(supervisor), rev)
                    etag = f'"rev-{rev}-{user["id"]}"'
                    bcache = getattr(self.server, '_boot_cache', None)
                    if bcache is None:
                        bcache = {}
                        self.server._boot_cache = bcache
                    if self.headers.get('If-None-Match') == etag:
                        self.send_data(304, b'', [('ETag', etag), ('Cache-Control', 'no-cache')])
                        return
                    entry = bcache.get(ckey)
                    now_m = time.monotonic()
                    if not entry or now_m > entry[2]:
                        value = self.server.operations.route(user, supervisor, self.command, path, body,
                            self.headers.get('Idempotency-Key', ''), urlsplit(self.path).query)
                        raw_bytes = json.dumps(value, ensure_ascii=False).encode('utf-8')
                        gz_bytes = gzip.compress(raw_bytes, compresslevel=5)
                        if len(bcache) > 32:
                            bcache.clear()
                        entry = (raw_bytes, gz_bytes, now_m + 5.0)
                        bcache[ckey] = entry
                    accept_enc = self.headers.get('Accept-Encoding', '')
                    if 'gzip' in accept_enc:
                        self.send_data(200, entry[1], [
                            ('Content-Type', 'application/json; charset=utf-8'),
                            ('Content-Encoding', 'gzip'),
                            ('Vary', 'Accept-Encoding'),
                            ('ETag', etag),
                            ('Cache-Control', 'no-cache'),
                        ])
                    else:
                        self.send_data(200, entry[0], [
                            ('Content-Type', 'application/json; charset=utf-8'),
                            ('Vary', 'Accept-Encoding'),
                            ('ETag', etag),
                            ('Cache-Control', 'no-cache'),
                        ])
                    return
                if self.command in ('GET', 'HEAD'):
                    value = self.server.operations.route(user, supervisor, self.command, path, body,
                        self.headers.get('Idempotency-Key', ''), urlsplit(self.path).query)
                else:
                    with LOCK:
                        value = self.server.operations.route(user, supervisor, self.command, path, body,
                            self.headers.get('Idempotency-Key', ''), urlsplit(self.path).query)
                        bcache = getattr(self.server, '_boot_cache', None)
                        if bcache:
                            bcache.clear()
                self.send_json(200, value)
                return
            if self.command in ('GET','HEAD') and path.startswith('/api/') and path != '/api/v1/info':
                user, supervisor = self.server.policy.actor(headers)
                if not supervisor and path != '/api/v1/user':
                    owned=re.fullmatch(r'/api/v1/tasks/(\d+)(?:/attachments(?:/\d+)?)?',path)
                    if not owned:
                        raise Denied('员工仅能访问本人的工作台任务与证明。')
                    self.server.operations.guard_engine_read(int(owned[1]),user)
            if not path.startswith('/api/'):
                if 'text/html' in self.headers.get('Accept', ''):
                    self.send_data(404, render_error_page(404, '这个页面走丢了', '你访问的地址不存在，请点击下方按钮回到展秋运营工作台。').encode('utf-8'), [
                        ('Content-Type', 'text/html; charset=utf-8'),
                        ('Cache-Control', 'no-store'),
                        ('Content-Security-Policy', "default-src 'self'; style-src 'unsafe-inline'; frame-ancestors 'none'"),
                        ('X-Frame-Options', 'DENY'),
                    ])
                else:
                    self.send_json(404,{'message':'请使用展秋运营工作台入口。'})
                return
            if path.startswith('/api/v1/workflow/'):
                if self.command not in ('GET', 'HEAD'):
                    raise Denied('新版任务请在运营工作台处理。')
                with LOCK:
                    user, supervisor = self.server.policy.actor(headers)
                    value = self.server.policy.workflow(user, supervisor, self.command, path, headers, body)
                self.send_json(200, value)
                return
            if self.command not in ('GET', 'HEAD', 'OPTIONS') and path not in PUBLIC_AUTH:
                with LOCK:
                    user, supervisor = self.server.policy.actor(headers)
                    self.server.policy.allow_write(user, supervisor, self.command, path, headers, body)
                    status, response_headers, result = self.server.policy.upstream(self.command, self.path, headers, body)
            else:
                with LOCK:
                    if accounts and path == '/api/v1/user/token/refresh':
                        refresh_user = accounts.guard_refresh(headers)
                    status, response_headers, result = self.server.policy.upstream(self.command, self.path, headers, body if length else None)
                    if accounts and 200 <= status < 300 and path in ('/api/v1/login', '/api/v1/user/token/refresh'):
                        signed = json.loads(result).get('token')
                        if signed:
                            accounts.login_session(signed, expected_user=refresh_user)
            self.send_data(status, result, response_headers)
        except Denied as error:
            self.send_json(error.status, {'code': 40301, 'message': error.message})
        except (ValueError, json.JSONDecodeError):
            self.send_json(400, {'code': 40001, 'message': '请求格式不正确。'})
        except (OSError, http.client.HTTPException):
            self.send_json(502, {'code': 50201, 'message': '服务暂不可用，请保留内容后重试。'})
        except Exception as error:
            print('gateway error:', type(error).__name__, flush=True)
            self.send_json(500, {'code': 50001, 'message': '操作未完成，请联系管理员。'})

    do_GET = do_HEAD = do_POST = do_PUT = do_PATCH = do_DELETE = do_OPTIONS = do_PROPFIND = do_REPORT = do_MKCALENDAR = handle_request


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--config', required=True)
    args = parser.parse_args()
    config = json.loads(Path(args.config).read_text())
    assert config['supervisor_ids'], 'At least one supervisor must be configured'
    server = ThreadingHTTPServer((config.get('host', '127.0.0.1'), config['port']), Handler)
    server.daemon_threads = True
    server.policy = Policy(config)
    from operations import Operations
    server.operations = Operations(server.policy, Denied, LOCK)
    server.policy.operations = server.operations
    if config.get('accounts_enabled'):
        from accounts import Accounts
        server.policy.accounts = Accounts(server.operations)
    threading.Thread(target=server.operations.run, daemon=True).start()
    threading.Thread(target=server.operations.delivery.run, daemon=True).start()
    print(f'Permission gateway listening on {server.server_address}', flush=True)
    server.serve_forever()
