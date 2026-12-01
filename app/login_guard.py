"""Persistent login rate limits and one-use challenges for repeated failures."""
import hashlib,secrets,time
class LoginGuard:
 def __init__(self,ops):
  self.ops=ops
  with ops.db() as db:db.executescript('''CREATE TABLE IF NOT EXISTS login_attempts(id INTEGER PRIMARY KEY,client_key TEXT NOT NULL,user_key TEXT NOT NULL,created REAL NOT NULL);
   CREATE INDEX IF NOT EXISTS login_attempts_window ON login_attempts(client_key,created);
   CREATE INDEX IF NOT EXISTS login_attempts_account ON login_attempts(user_key,created);
   CREATE TABLE IF NOT EXISTS login_challenges(id TEXT PRIMARY KEY,client_key TEXT NOT NULL,user_key TEXT NOT NULL,answer_hash TEXT NOT NULL,expires REAL NOT NULL,used INTEGER NOT NULL DEFAULT 0);''')
 def keys(self,remote,username):
  digest=lambda value:hashlib.sha256(value.encode()).hexdigest()
  return digest(remote),digest(str(username).lower())
 def account_failures(self,db,username,window=900):
  """按账号统计失败次数，与来源 IP 无关：多出口 IP 撞库也能被拦住。"""
  return db.execute('SELECT count(*) FROM login_attempts WHERE user_key=? AND created>?',
                    (self.keys('',username)[1],time.time()-window)).fetchone()[0]
 def require_clear(self,db,username,limit=20):
  """给不经过登录表单的密码核验（老板确认、邮箱绑定）复用同一套账号级限流。"""
  self.ops.require(self.account_failures(db,username)<limit,'该账号尝试次数过多，请15分钟后再试。',429)
 def check(self,db,remote,username,value):
  now=time.time();client,user=self.keys(remote,username)
  db.execute('DELETE FROM login_attempts WHERE created<?',(now-86400,));db.execute('DELETE FROM login_challenges WHERE expires<?',(now-86400,))
  all_fail=db.execute('SELECT count(*) FROM login_attempts WHERE client_key=? AND created>?',(client,now-900)).fetchone()[0]
  self.ops.require(all_fail<12,'登录尝试过于频繁，请15分钟后再试。',429)
  account_fail=self.account_failures(db,username)
  self.ops.require(account_fail<20,'该账号尝试次数过多，请15分钟后再试。',429)
  failures=db.execute('SELECT count(*) FROM login_attempts WHERE client_key=? AND user_key=? AND created>?',(client,user,now-900)).fetchone()[0]
  if failures<3 and account_fail<3:return None
  challenge_id=value.get('captcha_id','');answer=str(value.get('captcha_answer','')).strip()
  row=db.execute('SELECT * FROM login_challenges WHERE id=? AND client_key=? AND user_key=?',(challenge_id,client,user)).fetchone()
  if row and row['used']==0 and row['expires']>now:
   db.execute('UPDATE login_challenges SET used=1 WHERE id=?',(challenge_id,))
   if secrets.compare_digest(row['answer_hash'],hashlib.sha256((challenge_id+':'+answer).encode()).hexdigest()):return None
  if challenge_id:self.result(db,remote,username,False)
  a=secrets.randbelow(8)+1;b=secrets.randbelow(8)+1;cid=secrets.token_urlsafe(24)
  hashed=hashlib.sha256((cid+':'+str(a+b)).encode()).hexdigest()
  db.execute('INSERT INTO login_challenges VALUES(?,?,?,?,?,0)',(cid,client,user,hashed,now+300))
  return {'id':cid,'question':f'{a} + {b} = ?'}
 def result(self,db,remote,username,success):
  client,user=self.keys(remote,username)
  if success:db.execute('DELETE FROM login_attempts WHERE client_key=? AND user_key=?',(client,user))
  else:db.execute('INSERT INTO login_attempts(client_key,user_key,created) VALUES(?,?,?)',(client,user,time.time()))
