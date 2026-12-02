"""Managed staff accounts; passwords stay in the official engine, never in the workflow DB."""
import json
import os
from pathlib import Path
import pty
import re
import select
import subprocess
import time


class Accounts:
    def __init__(self, operations):
        self.ops = operations
        self.base = operations.base
        self.Error = operations.Error
        with operations.db() as db:
            db.executescript('''CREATE TABLE IF NOT EXISTS managed_accounts(
                id INTEGER PRIMARY KEY, username TEXT UNIQUE NOT NULL, name TEXT NOT NULL,
                status TEXT NOT NULL, created_by INTEGER NOT NULL, created REAL NOT NULL);
            CREATE TABLE IF NOT EXISTS account_sessions(
                token_hash TEXT PRIMARY KEY, user_id INTEGER NOT NULL, created REAL NOT NULL);
            CREATE TABLE IF NOT EXISTS account_revocations(user_id INTEGER PRIMARY KEY, changed REAL NOT NULL);
            ''')
        with operations.db() as db:
            db.execute('INSERT OR IGNORE INTO schema_version VALUES(7)')
        self.load_staff()
        from account_mail import AccountMail
        self.mail = AccountMail(self)
        from login_guard import LoginGuard
        self.login_guard = LoginGuard(self.ops)

    def load_staff(self):
        with self.ops.db() as db:
            rows = db.execute("SELECT id,username,name FROM managed_accounts WHERE status='active'").fetchall()
        configured = {a['id']: a for a in self.base.config['employees']}
        configured.update({r['id']: dict(r) for r in rows})
        self.base.config['employees'] = list(configured.values())

    def require(self, condition, message, status=400):
        if not condition:
            raise self.Error(message, status)

    def password(self, value):
        self.require(isinstance(value, str) and 8 <= len(value.encode()) <= 72,
                     '密码至少8位，UTF-8编码不能超过72字节。')
        self.require('\n' not in value and '\r' not in value and '\x00' not in value, '密码不能包含换行或空字符。')
        return value

    def verify_password(self, user, password):
        """敏感操作前的密码复核。走与登录表单相同的账号级限流，
        避免有人拿一个已登录的会话在这里无限次试密码。"""
        remote = 'confirm:' + str(user['id'])
        with self.ops.db() as db:
            self.login_guard.require_clear(db, user['username'])
        try:
            result = self.base.request_json({}, 'POST', '/login', {'username': user['username'], 'password': password})
        except self.Error:
            with self.ops.db() as db:
                self.login_guard.result(db, remote, user['username'], False)
            raise
        with self.ops.db() as db:
            self.login_guard.result(db, remote, user['username'], True)
            db.execute('DELETE FROM login_attempts WHERE user_key=?',
                       (self.login_guard.keys('', user['username'])[1],))
        return result

    def confirm_boss(self, user, headers, value):
        result = self.verify_password(user, value)
        fresh = {'Authorization': 'Bearer ' + result['token']}
        actor = self.base.request_json(fresh, 'GET', '/user')
        boss = actor['id'] in self.base.config['supervisor_ids']
        self.require(boss and actor['id'] == user['id'], '老板密码核验失败。', 403)
        return fresh

    def login_session(self, token, expected_user=None):
        import base64
        import hashlib
        try:
            payload = token.split('.')[1]
            claims = json.loads(base64.urlsafe_b64decode(payload + '=' * (-len(payload) % 4)))
            uid = int(claims['id'])
        except (ValueError, KeyError, IndexError):
            return
        self.require(expected_user is None or uid == expected_user, '登录账号与续期会话不一致，请重新登录。', 401)
        with self.ops.db() as db:
            db.execute('INSERT OR REPLACE INTO account_sessions VALUES(?,?,?)',
                       (hashlib.sha256(token.encode()).hexdigest(), uid, time.time()))
            # 每次续期顺手清理 30 天前的会话行，避免表无限增长。
            db.execute('DELETE FROM account_sessions WHERE created<?', (time.time() - 30 * 86400,))

    def guard_refresh(self, headers):
        # An expired access JWT can refresh only with its recorded session AND the engine's valid refresh cookie.
        import hashlib
        token = next((v[7:] for k,v in headers.items() if k.lower()=='authorization' and v.startswith('Bearer ')), '')
        with self.ops.db() as db:
            session = db.execute('SELECT user_id,created FROM account_sessions WHERE token_hash=?',
                                 (hashlib.sha256(token.encode()).hexdigest(),)).fetchone()
            self.require(session is not None, '登录会话已失效，请重新登录。', 401)
            revoked = db.execute('SELECT changed FROM account_revocations WHERE user_id=?', (session['user_id'],)).fetchone()
            self.require(not revoked or session['created'] > revoked['changed'], '密码已变更，请重新登录。', 401)
            return session['user_id']

    def guard_session(self, user, headers):
        import hashlib
        token = next((v[7:] for k, v in headers.items() if k.lower() == 'authorization' and v.startswith('Bearer ')), '')
        if not token:
            return
        with self.ops.db() as db:
            session = db.execute('SELECT created FROM account_sessions WHERE token_hash=? AND user_id=?',
                                 (hashlib.sha256(token.encode()).hexdigest(), user['id'])).fetchone()
            revoked = db.execute('SELECT changed FROM account_revocations WHERE user_id=?', (user['id'],)).fetchone()
        # 会话行是登出的唯一凭据：登出即删除本行，令牌立即失效（不再依赖"曾经改过密码"）。
        self.require(session is not None, '登录会话已失效，请重新登录。', 401)
        self.require(not revoked or session['created'] > revoked['changed'], '密码已变更，请重新登录。', 401)

    def logout(self, headers):
        import hashlib
        token = next((v[7:] for k, v in headers.items() if k.lower() == 'authorization' and v.startswith('Bearer ')), '')
        if not token:
            return
        with self.ops.db() as db:
            db.execute('DELETE FROM account_sessions WHERE token_hash=?',
                       (hashlib.sha256(token.encode()).hexdigest(),))
        if hasattr(self.base, 'clear_actor_cache'): self.base.clear_actor_cache()

    def revoke(self, uid):
        with self.ops.db() as db:
            db.execute('INSERT OR REPLACE INTO account_revocations VALUES(?,?)', (uid, time.time()))
            db.execute('DELETE FROM account_sessions WHERE user_id=?', (uid,))
            db.execute('UPDATE account_links SET used=? WHERE user_id=? AND used IS NULL', (time.time(), uid))
        if hasattr(self.base, 'clear_actor_cache'): self.base.clear_actor_cache()

    def run_password_cli(self, arguments, password):
        # Use the official interactive CLI so the password is never visible in argv or logs.
        config = self.base.config.get('account_engine_config')
        binary = self.base.config.get('account_engine_binary')
        self.require(config and binary, '此环境尚未启用老板重置密码，请联系服务器管理员。', 503)
        master, slave = pty.openpty()
        child = None
        try:
            child = subprocess.Popen([binary, 'user', *arguments, '--config', config],
                                     stdin=slave, stdout=slave, stderr=slave, close_fds=True)
            os.close(slave); slave = None
            output = b''; sent = 0; deadline = time.monotonic() + 15
            while time.monotonic() < deadline:
                ready, _, _ = select.select([master], [], [], .1)
                if ready:
                    try:
                        chunk = os.read(master, 8192)
                    except OSError:
                        break
                    if not chunk:
                        break
                    output = (output + chunk)[-8192:]
                    if b'password' in output.lower() and (b':' in output or b'?' in output) and sent < 2:
                        os.write(master, password.encode() + b'\n'); sent += 1; output = b''
                if child.poll() is not None:
                    break
            if child.poll() is None:
                child.kill()
            self.require(child.wait(timeout=3) == 0 and sent > 0, '官方引擎未确认账号操作成功，请检查用户名是否重复或稍后重试。', 502)
        finally:
            os.close(master)
            if slave is not None:
                os.close(slave)
            if child is not None and child.poll() is None:
                child.kill(); child.wait()

    def reset_official_password(self, uid, password):
        self.run_password_cli(['reset-password', str(uid), '--direct'], password)

    def register(self, value, remote):
        self.mail.limit('registration-ip:' + remote, 5, 3600)
        username, name, email = value.get('username', ''), value.get('name', ''), value.get('email', '')
        password = self.password(value.get('password'))
        self.require(isinstance(username, str) and re.fullmatch(r'[A-Za-z0-9_-]{3,64}', username), '用户名需3～64位字母、数字、下划线或短横线。')
        self.require(isinstance(name, str) and 1 <= len(name.strip()) <= 80, '请填写员工称呼，不超过80字。')
        email = self.mail.email(email)
        with self.ops.db() as db:
            self.require(db.execute("SELECT COUNT(*) FROM managed_accounts WHERE status='pending'").fetchone()[0] < 30, '待确认账号已满，请联系老板处理。', 429)
            self.require(not db.execute('SELECT 1 FROM managed_accounts WHERE username=? COLLATE NOCASE', (username,)).fetchone(), '用户名已被使用，请换一个。', 409)
        self.run_password_cli(['create', '--username', username, '--email', email], password)
        session = self.base.request_json({}, 'POST', '/login', {'username': username, 'password': password})
        created = self.base.request_json({'Authorization': 'Bearer ' + session['token']}, 'GET', '/user')
        with self.ops.db() as db:
            db.execute('INSERT INTO managed_accounts VALUES(?,?,?,?,?,?)', (created['id'], created['username'], name.strip(), 'pending', 0, time.time()))
            self.ops.event(db, None, 0, 'account_registration_requested', None, {'user_id': created['id'], 'username': created['username']})
        return {'message': '注册申请已提交，请联系老板确认；通过后使用你设置的账号和密码登录。'}

    def route(self, user, boss, method, path, value, headers):
        if path == '/accounts/password' and method == 'POST':
            new = self.password(value.get('new_password'))
            old = value.get('old_password')
            self.require(isinstance(old, str) and bool(old), '请填写当前密码。')
            self.require(old != new, '新密码不能与当前密码相同。')
            self.base.request_json(headers, 'POST', '/user/password', {'old_password': old, 'new_password': new})
            self.revoke(user['id'])
            with self.ops.db() as db:
                self.ops.event(db, None, user['id'], 'account_password_changed', None, detail={'user_id': user['id']})
            return {'message': '密码已修改，请用新密码重新登录。'}
        if path == '/accounts/mail' and method == 'GET':
            state = self.mail.status(user['id'])
            if not boss:
                state = {k: state[k] for k in ('configured', 'bound_email')}
            return state
        if path == '/accounts/email/bind' and method == 'POST':
            credentials = self.verify_password(user, value.get('password'))
            verified = self.base.request_json({'Authorization': 'Bearer ' + credentials['token']}, 'GET', '/user')
            self.require(verified['id'] == user['id'], '当前密码核验失败。', 403)
            self.mail.limit('bind:' + str(user['id']), 3)
            return self.mail.link(user['id'], self.mail.email(value.get('email')), 'bind')
        self.require(boss, '只有老板可以管理员工账号。', 403)
        if path == '/accounts/engine-scope' and method == 'POST':
            from engine_scope import ensure
            return ensure(self.ops,user,boss,headers)
        if path == '/accounts/registrations' and method == 'GET':
            with self.ops.db() as db:
                return {'pending': [dict(r) for r in db.execute("SELECT id,username,name,created FROM managed_accounts WHERE status='pending' ORDER BY created")]}
        if path == '/accounts/approve' and method == 'POST':
            uid=value.get('user_id')
            self.require(type(uid) is int, '请选择待确认员工。')
            with self.ops.db() as db:
                row=db.execute("SELECT * FROM managed_accounts WHERE id=? AND status='pending'", (uid,)).fetchone()
            self.require(row is not None, '申请不存在或已处理。', 404)
            project=self.base.config['engine_project_id']
            members=self.base.request_json(headers, 'GET', f'/projects/{project}/users') or []
            if not any(a['id']==uid for a in members):
                self.base.request_json(headers, 'PUT', f'/projects/{project}/users', {'username':row['username'],'permission':1})
            with self.ops.db() as db:
                db.execute("UPDATE managed_accounts SET status='active' WHERE id=? AND status='pending'", (uid,))
                self.ops.event(db, None, user['id'], 'account_registration_approved', None, {'user_id':uid})
            self.load_staff()
            return {'message':'已确认员工账号，请到店铺管理中分配店铺。'}
        if path == '/accounts/reject' and method == 'POST':
            uid=value.get('user_id')
            self.require(type(uid) is int, '请选择待确认员工。')
            with self.ops.db() as db:
                row=db.execute("SELECT * FROM managed_accounts WHERE id=? AND status='pending'", (uid,)).fetchone()
                self.require(row is not None, '申请不存在或已处理。', 404)
                db.execute("UPDATE managed_accounts SET status='rejected' WHERE id=? AND status='pending'", (uid,))
                self.ops.event(db, None, user['id'], 'account_registration_rejected', None, {'user_id':uid, 'username':row['username']})
            self.revoke(uid)
            return {'message':'已拒绝该注册申请，名额已释放。'}
        if path == '/accounts' and method == 'GET':
            return {'employees': self.base.config['employees'], 'registration': 'managed',
                    'recovery': 'boss_reset', 'email_recovery_enabled': self.mail.status()['configured']}
        self.require(method == 'POST', '账号接口不存在。', 404)
        self.require(path in ('/accounts/create', '/accounts/reset', '/accounts/mail'), '账号接口不存在。', 404)
        fresh = self.confirm_boss(user, headers, value.get('boss_password'))
        if path == '/accounts/mail':
            self.mail.limit('config-test:' + str(user['id']), 3)
            return self.mail.configure(value)
        if path == '/accounts/create':
            username = value.get('username', '')
            name = value.get('name', '')
            email = value.get('email', '')
            password = self.password(value.get('password'))
            self.require(isinstance(username, str) and re.fullmatch(r'[A-Za-z0-9_-]{3,64}', username), '用户名需3～64位字母、数字、下划线或短横线。')
            self.require(isinstance(name, str) and 1 <= len(name.strip()) <= 80, '请填写员工称呼，不超过80字。')
            self.require(isinstance(email, str) and len(email) <= 250 and re.fullmatch(r'[^\s@]+@[^\s@]+\.[^\s@]+', email), '请填写有效邮箱；当前不会发送邮件。')
            with self.ops.db() as db:
                existing = db.execute('SELECT * FROM managed_accounts WHERE username=?', (username,)).fetchone()
            self.require(not existing or existing['status'] == 'provisioning', '此员工账号已开通，请勿重复创建。', 409)
            if existing:
                account = dict(existing)
            else:
                self.run_password_cli(['create', '--username', username, '--email', email], password)
                session = self.base.request_json({}, 'POST', '/login', {'username': username, 'password': password})
                created = self.base.request_json({'Authorization': 'Bearer ' + session['token']}, 'GET', '/user')
                account = {'id': created['id'], 'username': created['username'], 'name': name.strip()}
                with self.ops.db() as db:
                    db.execute('INSERT INTO managed_accounts VALUES(?,?,?,?,?,?)',
                               (account['id'], account['username'], account['name'], 'provisioning', user['id'], time.time()))
            project = self.base.config['engine_project_id']
            members = self.base.request_json(fresh, 'GET', f'/projects/{project}/users') or []
            if not any(a['id'] == account['id'] for a in members):
                self.base.request_json(fresh, 'PUT', f'/projects/{project}/users', {'username': account['username'], 'permission': 1})
            with self.ops.db() as db:
                db.execute("UPDATE managed_accounts SET status='active' WHERE id=?", (account['id'],))
                self.ops.event(db, None, user['id'], 'account_created', None, detail={'user_id': account['id'], 'username': account['username']})
            self.load_staff()
            return {'message': '员工账号已开通。请私下交付初始密码，员工首次登录后自行修改，并在店铺管理中分配负责店铺。', 'user_id': account['id']}
        uid = value.get('user_id')
        self.require(type(uid) is int and uid in {e['id'] for e in self.base.config['employees']}
                     and uid not in self.base.config['supervisor_ids'], '只能重置已配置的员工账号，不能用此入口重置老板。', 403)
        password = self.password(value.get('password'))
        self.reset_official_password(uid, password)
        self.revoke(uid)
        with self.ops.db() as db:
            self.ops.event(db, None, user['id'], 'account_password_reset', None, detail={'user_id': uid})
        return {'message': '员工密码已重置，原工作台登录已失效。请私下交付临时密码并让员工自行修改。'}
