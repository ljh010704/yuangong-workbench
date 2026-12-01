"""QQ SMTP and one-use account links. No customer/order data is sent by this module."""
from email.message import EmailMessage
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import smtplib
import ssl
import time
from urllib.parse import urlsplit


class AccountMail:
    def __init__(self, accounts):
        self.accounts = accounts
        self.ops = accounts.ops
        self.require = accounts.require
        self.file = Path(self.ops.path).parent / 'account-mail.json'
        with self.ops.db() as db:
            db.executescript('''CREATE TABLE IF NOT EXISTS account_emails(
                user_id INTEGER PRIMARY KEY, email TEXT UNIQUE COLLATE NOCASE NOT NULL, verified REAL NOT NULL);
            CREATE TABLE IF NOT EXISTS account_links(
                hash TEXT PRIMARY KEY, user_id INTEGER NOT NULL, kind TEXT NOT NULL,
                email TEXT NOT NULL, expires REAL NOT NULL, used REAL, created REAL NOT NULL);
            CREATE TABLE IF NOT EXISTS account_mail_limits(key TEXT PRIMARY KEY, started REAL NOT NULL, count INTEGER NOT NULL);
            ''')

    def config(self):
        return json.loads(self.file.read_text()) if self.file.exists() else {}

    def status(self, uid=None):
        config = self.config()
        with self.ops.db() as db:
            row = db.execute('SELECT email FROM account_emails WHERE user_id=?', (uid,)).fetchone()
        return {'configured': bool(config.get('authorization')), 'sender': config.get('sender', ''),
                'base_url': config.get('base_url', ''), 'bound_email': row['email'] if row else '',
                'host': 'smtp.qq.com', 'port': 465}

    def email(self, value):
        self.require(isinstance(value, str) and len(value) <= 250 and re.fullmatch(r'[^\s@<>]+@[^\s@<>]+\.[^\s@<>]+', value), '请填写有效邮箱地址。')
        return value.strip().lower()

    def send(self, config, recipient, subject, text):
        message = EmailMessage()
        message['From'] = config['sender']; message['To'] = recipient; message['Subject'] = subject
        message.set_content(text)
        try:
            with smtplib.SMTP_SSL('smtp.qq.com', 465, timeout=15, context=ssl.create_default_context()) as smtp:
                smtp.login(config['sender'], config['authorization'])
                smtp.send_message(message)
        except (OSError, smtplib.SMTPException):
            raise self.accounts.Error('邮件未确认发送成功。请检查QQ邮箱SMTP授权码、网络或发信限制，勿反复点击。', 502)

    def configure(self, value):
        sender = self.email(value.get('sender'))
        self.require(sender.endswith('@qq.com') or sender.endswith('@foxmail.com'), '这里配置QQ邮箱，请使用@qq.com或@foxmail.com地址。')
        old = self.config(); authorization = value.get('authorization') or (old.get('authorization') if old.get('sender') == sender else '')
        self.require(isinstance(authorization, str) and re.fullmatch(r'[A-Za-z]{16}', authorization), '请填写QQ邮箱生成的16位SMTP授权码，不能填写QQ登录密码。')
        url = value.get('base_url', '').rstrip('/')
        try:
            parsed = urlsplit(url); port = parsed.port
        except (ValueError, AttributeError):
            raise self.accounts.Error('请填写有效的工作台访问地址。', 400)
        self.require(parsed.scheme in ('http', 'https') and parsed.hostname and not parsed.username and not parsed.password
                     and parsed.path == '/workbench' and not parsed.query and not parsed.fragment,
                     '请填写以/workbench结尾的工作台地址，不带账号、参数或片段。')
        self.require(parsed.scheme == 'https' or parsed.hostname in ('localhost', '127.0.0.1', '[::1]', '::1'), '外网邮件链接必须使用HTTPS。')
        config = {'sender': sender, 'authorization': authorization, 'base_url': url}
        self.send(config, sender, '【抖店运营】邮件服务测试', '这是一封由老板点击配置按钮发送的测试邮件。SMTP服务器受理不代表邮件已进入收件箱，请检查收件箱或垃圾邮件。未发送任何客户或订单资料。')
        temporary = self.file.with_suffix('.tmp')
        fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, 'w') as stream:
            json.dump(config, stream, ensure_ascii=False)
        os.replace(temporary, self.file)
        return {'message': 'QQ邮箱已配置，测试邮件已交SMTP服务器受理。请实际检查收件箱；再为账号绑定找回邮箱。'}

    def limit(self, key, maximum=5, seconds=3600):
        now = time.time()
        with self.ops.db() as db:
            row = db.execute('SELECT * FROM account_mail_limits WHERE key=?', (key,)).fetchone()
            if row and now - row['started'] < seconds:
                self.require(row['count'] < maximum, '操作过于频繁，请稍后再试。', 429)
                db.execute('UPDATE account_mail_limits SET count=count+1 WHERE key=?', (key,))
            else:
                db.execute('INSERT OR REPLACE INTO account_mail_limits VALUES(?,?,1)', (key, now))

    def link(self, uid, email, kind):
        config = self.config()
        self.require(bool(config.get('authorization')), '老板尚未配置邮件服务。员工可先联系老板重置；老板可使用本机恢复指引。', 503)
        self.limit('outgoing-per-day', 50, 86400)
        token = secrets.token_urlsafe(32); digest = hashlib.sha256(token.encode()).hexdigest(); now = time.time()
        with self.ops.db() as db:
            db.execute('INSERT INTO account_links VALUES(?,?,?,?,?,NULL,?)', (digest, uid, kind, email, now + 1800, now))
        action = 'verify-email' if kind == 'bind' else 'reset-password'
        link = config['base_url'] + '#' + action + '=' + token
        try:
            self.send(config, email, '【抖店运营】' + ('验证找回邮箱' if kind == 'bind' else '重置账号密码'),
                      '请在30分钟内打开以下链接，仅可使用一次：\n\n' + link + '\n\n如果不是你本人操作，请忽略本邮件。不要把链接转发他人。\n本邮件不包含客户或订单信息。')
        except Exception:
            with self.ops.db() as db:
                db.execute('DELETE FROM account_links WHERE hash=?', (digest,))
            raise
        return {'message': '邮件已交SMTP服务器受理，请检查收件箱或垃圾邮件。链接30分钟内有效。'}

    def public(self, action, value, remote):
        self.limit('ip:' + remote, 10, 3600)
        if action == 'forgot':
            email = self.email(value.get('email'))
            self.require(self.status()['configured'], '老板尚未配置邮件服务，请使用页面中的人工找回指引。', 503)
            self.limit('email:' + hashlib.sha256(email.encode()).hexdigest(), 3, 3600)
            with self.ops.db() as db:
                row = db.execute('SELECT user_id,email FROM account_emails WHERE email=? COLLATE NOCASE', (email,)).fetchone()
            if row:
                # A failed provider request must not reveal whether the email is registered.
                try:
                    self.link(row['user_id'], row['email'], 'reset')
                except self.accounts.Error:
                    pass
            return {'message': '如果该邮箱已验证绑定，系统会尝试发送重置邮件。请检查收件箱或联系老板，不会显示账号是否存在。'}
        self.require(action in ('verify', 'reset'), '接口不存在。', 404)
        token = value.get('token', '')
        self.require(isinstance(token, str) and 20 <= len(token) <= 200, '链接无效，请重新申请。')
        digest = hashlib.sha256(token.encode()).hexdigest()
        with self.ops.db() as db:
            row = db.execute('SELECT * FROM account_links WHERE hash=?', (digest,)).fetchone()
        self.require(row and row['used'] is None and row['expires'] > time.time(), '链接已过期或已使用，请重新申请。', 400)
        self.require(row['kind'] == ('bind' if action == 'verify' else 'reset'), '此链接不能用于当前操作。')
        if action == 'verify':
            with self.ops.db() as db:
                duplicate = db.execute('SELECT user_id FROM account_emails WHERE email=? COLLATE NOCASE', (row['email'],)).fetchone()
                self.require(not duplicate or duplicate['user_id'] == row['user_id'], '此邮箱已绑定其他账号。', 409)
                db.execute('INSERT OR REPLACE INTO account_emails VALUES(?,?,?)', (row['user_id'], row['email'], time.time()))
                db.execute('UPDATE account_links SET used=? WHERE user_id=? AND kind=? AND used IS NULL', (time.time(), row['user_id'], 'bind'))
            return {'message': '找回邮箱已验证，今后可以用此邮箱找回密码。'}
        password = self.accounts.password(value.get('new_password'))
        with self.ops.db() as db:
            bound = db.execute('SELECT email FROM account_emails WHERE user_id=?', (row['user_id'],)).fetchone()
        self.require(bound and bound['email'] == row['email'], '找回邮箱已变化，请重新申请。')
        self.accounts.reset_official_password(row['user_id'], password)
        self.accounts.revoke(row['user_id'])
        with self.ops.db() as db:
            db.execute("UPDATE account_links SET used=? WHERE user_id=? AND kind='reset' AND used IS NULL", (time.time(), row['user_id']))
            self.ops.event(db, None, row['user_id'], 'account_email_reset', None, {'user_id': row['user_id']})
        return {'message': '密码已重置，原登录已失效。请用新密码登录。'}
