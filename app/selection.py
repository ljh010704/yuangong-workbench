"""Shared selection inbox. URLs are parsed locally and never fetched."""
import json
import re
import uuid
from datetime import datetime
from urllib.parse import urlsplit, urlunsplit
from zoneinfo import ZoneInfo


class Selection:
 def __init__(self,ops):
  self.ops=ops
  with ops.db() as db:
   db.executescript('''
   CREATE TABLE IF NOT EXISTS selection_submissions(id TEXT PRIMARY KEY,actor INTEGER NOT NULL,raw TEXT NOT NULL,created REAL NOT NULL);
   CREATE TABLE IF NOT EXISTS selection_items(id TEXT PRIMARY KEY,url TEXT NOT NULL UNIQUE,submission_id TEXT NOT NULL,created REAL NOT NULL);
   CREATE TABLE IF NOT EXISTS selection_batches(id TEXT PRIMARY KEY,employee_id INTEGER NOT NULL,shop_id TEXT,created REAL NOT NULL,copied REAL,confirmed REAL,cancelled REAL);
   CREATE TABLE IF NOT EXISTS selection_batch_items(batch_id TEXT NOT NULL,item_id TEXT NOT NULL,active INTEGER NOT NULL DEFAULT 1,PRIMARY KEY(batch_id,item_id));
   CREATE TABLE IF NOT EXISTS selection_submission_items(submission_id TEXT NOT NULL,item_id TEXT NOT NULL,PRIMARY KEY(submission_id,item_id));
   CREATE TABLE IF NOT EXISTS selection_skips(id TEXT PRIMARY KEY,actor TEXT NOT NULL,raw TEXT NOT NULL,matched TEXT NOT NULL,created REAL NOT NULL);
   CREATE TABLE IF NOT EXISTS brand_restrictions(brand TEXT PRIMARY KEY,kind TEXT,change TEXT);
   CREATE TABLE IF NOT EXISTS collector_ips(ip TEXT PRIMARY KEY,employee_id INTEGER,last_seen REAL);
   CREATE TABLE IF NOT EXISTS collector_accounts(username TEXT PRIMARY KEY,employee_id INTEGER,token_key TEXT,device TEXT,first_seen REAL,last_seen REAL);
   CREATE TABLE IF NOT EXISTS collector_devices(key TEXT PRIMARY KEY,device TEXT,employee_id INTEGER,first_seen REAL,last_seen REAL,items INTEGER NOT NULL DEFAULT 0);
   CREATE TABLE IF NOT EXISTS selection_overrides(id TEXT PRIMARY KEY,actor TEXT NOT NULL,raw TEXT NOT NULL,matched TEXT NOT NULL,created REAL NOT NULL);
   CREATE UNIQUE INDEX IF NOT EXISTS selection_one_active_claim ON selection_batch_items(item_id) WHERE active=1;
   CREATE TABLE IF NOT EXISTS selection_events(id INTEGER PRIMARY KEY,batch_id TEXT,actor INTEGER NOT NULL,action TEXT NOT NULL,detail TEXT NOT NULL,created REAL NOT NULL);
   ''')
   columns={r[1] for r in db.execute('PRAGMA table_info(selection_submissions)')}
   if 'recognized' not in columns:db.execute('ALTER TABLE selection_submissions ADD COLUMN recognized INTEGER')
   batch_cols={r[1] for r in db.execute('PRAGMA table_info(selection_batches)')}
   # listed：这批链接的实际使用时间。没有它，「领取/复制」永远无法证明产出。
   for name,ddl in (('listed','REAL'),('listed_by','INTEGER')):
    if name not in batch_cols:db.execute(f'ALTER TABLE selection_batches ADD COLUMN {name} {ddl}')
   db.execute('CREATE INDEX IF NOT EXISTS selection_batches_open ON selection_batches(copied,cancelled,created)')
   item_cols={r[1] for r in db.execute('PRAGMA table_info(selection_items)')}
   for name,ddl in (('title',"TEXT NOT NULL DEFAULT ''"),('price_cents','INTEGER'),('price_max_cents','INTEGER'),
                    ('sku_json',"TEXT NOT NULL DEFAULT ''"),('meta_json',"TEXT NOT NULL DEFAULT ''"),('restricted_json',"TEXT NOT NULL DEFAULT ''"),('device_key',"TEXT NOT NULL DEFAULT ''"),('device_ip',"TEXT NOT NULL DEFAULT ''"),
                    ('source',"TEXT NOT NULL DEFAULT 'share'"),('enriched_at','REAL'),('updated', 'REAL'),('product_key',"TEXT NOT NULL DEFAULT ''"),
                    ('shop_name',"TEXT NOT NULL DEFAULT ''"),('issue_json',"TEXT NOT NULL DEFAULT ''"),('deleted_at','REAL'),('deleted_by','INTEGER')):
    if name not in item_cols:db.execute(f'ALTER TABLE selection_items ADD COLUMN {name} {ddl}')
   columns={r[1] for r in db.execute('PRAGMA table_info(selection_items)')}
   if 'available' not in columns:db.execute('ALTER TABLE selection_items ADD COLUMN available INTEGER NOT NULL DEFAULT 1')

 def urls(self,raw):
  found=[]
  for match in re.findall(r'https?://[^\s<>"\'，。；、）]+',raw):
   try:
    p=urlsplit(match.rstrip('.,;!?)]}'))
    host=(p.hostname or '').lower()
    if p.scheme!='https' or not (host=='douyin.com' or host.endswith('.douyin.com')) or p.username or p.password or p.port not in (None,443):continue
    # Short-link queries can carry identity; only exact normalized links are treated as duplicates.
    url=urlunsplit(('https',host,p.path,p.query,''))
    found.append(url)
   except ValueError:continue
  return found

 NOISE={'抖音','抖音商城','拼多多','淘宝','快手','天猫','京东','商城'}

 def title_for(self,raw,url):
  try:
   after=raw.split(url,1)[1]
  except IndexError:
   return ''
  after=re.split(r'https?://',after,1)[0]
  text=re.sub(r'[\U0001F300-\U0001FAFF\u2600-\u27BF]','',after)
  text=re.sub(r'\s+',' ',text).strip(' ·|，,、。')
  return text[:60]

 def goods_detail(self,redirect):
  """从 shareRedirect 里解析 goods_detail 参数：标题/销量/价格/图片。
  抖音分享长链的 goods_detail 是 URL 编码的 JSON，含真实销量与价格区间。"""
  if not redirect:return {}
  try:
   from urllib.parse import urlparse,parse_qs
   q=urlparse(redirect).query
   if not q:return {}
   gd=(parse_qs(q).get('goods_detail') or [''])[0]
   if not gd:return {}
   data=json.loads(gd)
   out={}
   t=data.get('title')
   if isinstance(t,str) and t.strip():out['title']=t.strip()
   s=data.get('sales')
   if isinstance(s,(int,float)):out['sales']=int(s)
   for k in ('min_price','max_price'):
    v=data.get(k)
    if isinstance(v,(int,float)) and v>0:out[k]=int(v)
   img=data.get('img') or {}
   urls=img.get('url_list') or []
   if urls and isinstance(urls[0],str):out['image']=urls[0]
   return out
  except Exception:
   return {}

 def enrich_item(self,item_id):
  """解析抖音短链补全标题与价格区间；失败静默，不影响入库。"""
  import enrich,time
  try:
   row=None
   # 补全线程由 submit 事务内部启动，此时新行尚未提交，另一条连接读不到；
   # 重试几次等提交完成，否则补全永远静默失效。
   for _ in range(4):
    with self.ops.db() as db:
     row=db.execute('SELECT url,title FROM selection_items WHERE id=?',(item_id,)).fetchone()
    if row and row['url']:break
    time.sleep(0.25)
   if not row or not row['url']:return
   data=enrich.parse(row['url'])
   if not data:return
   meta={k:data.get(k) for k in ('sales','image','landing') if data.get(k)}
   with self.ops.db() as db:
    db.execute('''UPDATE selection_items SET title=CASE WHEN ?<>'' THEN ? ELSE title END,
                  price_cents=COALESCE(?,price_cents), price_max_cents=COALESCE(?,price_max_cents),
                  meta_json=?, enriched_at=?, updated=? WHERE id=?''',
               (data.get('title') or '',data.get('title') or '',data.get('price_cents'),
                data.get('price_max_cents'),json.dumps(meta,ensure_ascii=False),self.ops.clock(),self.ops.clock(),item_id))
  except Exception:
   pass

 def _enrich_pool(self):
  pool = getattr(self, '_pool', None)
  if pool is None:
   from concurrent.futures import ThreadPoolExecutor
   pool = ThreadPoolExecutor(max_workers=3, thread_name_prefix='selection-enrich')
   self._pool = pool
  return pool

 def enrich_async(self,item_ids):
  pool = self._enrich_pool()
  for item_id in item_ids or []:
   pool.submit(self.enrich_item, item_id)

 def ingest(self,db,payload,auth='',device='',client_ip=''):
  """采集端上报入库。爱上货格式（states/nodes）优先，其他结构走宽松解析。"""
  if isinstance(payload,dict) and isinstance(payload.get('states'),list) and payload['states']:
   return self.ingest_collector(db,payload,auth,device,client_ip)
  records=self.collector_records(payload)
  boss=self.ops.base.config['supervisor_ids'][0]
  employee=payload.get('employee_id') if isinstance(payload,dict) else None
  actor=int(employee) if type(employee) is int and employee in [e['id'] for e in self.ops.base.config['employees']] else boss
  now=self.ops.clock();added=updated=0;skipped=[];seen=0
  for rec in records:
   url=rec.get('url');seen+=1
   if not url:continue
   title=rec.get('title') or '';price=rec.get('price_cents');skus=rec.get('skus') or []
   raw=(title+' '+url).strip()
   hits=self.brand_hits(db,raw)
   if hits:
    db.execute('INSERT INTO selection_skips(id,actor,raw,matched,created) VALUES(?,?,?,?,?)',
               (str(uuid.uuid4()),str(actor),raw,json.dumps(hits,ensure_ascii=False),now))
    skipped.append({'url':url,'brands':[h['brand'] for h in hits]});continue
   row=db.execute('SELECT id FROM selection_items WHERE url=?',(url,)).fetchone()
   if row:
    db.execute('UPDATE selection_items SET title=COALESCE(NULLIF(?,\'\'),title),price_cents=COALESCE(?,price_cents),sku_json=CASE WHEN ?<>\'\' THEN ? ELSE sku_json END,source=\'collector\',enriched_at=?,updated=? WHERE id=?',
               (title,price,json.dumps(skus,ensure_ascii=False),json.dumps(skus,ensure_ascii=False),now,now,row['id']))
    updated+=1
   else:
    sid=str(uuid.uuid4());iid=str(uuid.uuid4())
    db.execute('INSERT INTO selection_submissions(id,actor,raw,created,recognized) VALUES(?,?,?,?,1)',(sid,actor,raw,now))
    db.execute('INSERT INTO selection_items(id,url,submission_id,created,available,title,price_cents,sku_json,source,enriched_at,updated) VALUES(?,?,?,?,1,?,?,?,\'collector\',?,?)',
               (iid,url,sid,now,title,price,json.dumps(skus,ensure_ascii=False),now,now))
    db.execute('INSERT OR IGNORE INTO selection_submission_items VALUES(?,?)',(sid,iid))
    added+=1
  return {'added':added,'updated':updated,'skipped':skipped,'records':seen,
          'message':f'采集入库：新增 {added}，更新 {updated}'+(f'，品牌限售跳过 {len(skipped)}' if skipped else '')}

 def bind_account(self,db,username,auth,device):
  """记录采集端账号与其令牌；能按姓名/用户名自动匹配员工的就自动绑定。"""
  import hashlib
  name=str(username or '').strip()[:60]
  if not name:return {'message':'缺少账号'}
  key=hashlib.sha256((auth or '').encode()).hexdigest()[:16] if auth else ''
  now=self.ops.clock()
  row=db.execute('SELECT employee_id FROM collector_accounts WHERE username=?',(name,)).fetchone()
  employee=row['employee_id'] if row else None
  if row is None:
   norm=name.lower().replace('_','').replace('-','').replace(' ','')
   for e in self.ops.base.config['employees']:
    for cand in (e.get('username'),e.get('name')):
     if not cand:continue
     if str(cand).lower().replace('_','').replace('-','').replace(' ','')==norm:
      employee=e['id'];break
    if employee:break
  db.execute('INSERT INTO collector_accounts(username,employee_id,token_key,device,first_seen,last_seen) VALUES(?,?,?,?,?,?) '
             'ON CONFLICT(username) DO UPDATE SET token_key=excluded.token_key,device=excluded.device,last_seen=excluded.last_seen,'
             'employee_id=COALESCE(collector_accounts.employee_id,excluded.employee_id)',
             (name,employee,key,(device or '')[-60:],now,now))
  owner=None
  if employee:owner=next((e.get('name') or e.get('username') for e in self.ops.base.config['employees'] if e['id']==employee),None)
  return {'message':'账号已记录','username':name,'owner':owner}

 def account_employee(self,db,auth):
  import hashlib
  key=hashlib.sha256((auth or '').encode()).hexdigest()[:16] if auth else ''
  if not key:return None
  row=db.execute('SELECT employee_id FROM collector_accounts WHERE token_key=?',(key,)).fetchone()
  return row['employee_id'] if row and row['employee_id'] else None

 def device_employee(self,db,auth,device):
  """按采集端令牌归属员工；未认领则记老板名下并登记设备。"""
  import hashlib
  key=hashlib.sha256((auth or 'anonymous').encode()).hexdigest()[:16] if auth else ''
  boss=self.ops.base.config['supervisor_ids'][0]
  by_account=self.account_employee(db,auth)
  if by_account:
   if key:
    now=self.ops.clock()
    db.execute('INSERT INTO collector_devices(key,device,employee_id,first_seen,last_seen,items) VALUES(?,?,?,?,?,1) '
               'ON CONFLICT(key) DO UPDATE SET last_seen=excluded.last_seen,items=items+1',
               (key,(device or '')[-60:],by_account,now,now))
   return by_account,key
  model=(device or '')[-60:]
  if key:
   row=db.execute('SELECT employee_id,items FROM collector_devices WHERE key=?',(key,)).fetchone()
   now=self.ops.clock()
   if row:
    db.execute('UPDATE collector_devices SET last_seen=?,device=CASE WHEN ?<>\'\' THEN ? ELSE device END,items=items+1 WHERE key=?',(now,model,model,key))
    return (row['employee_id'] or boss),key
   db.execute('INSERT INTO collector_devices(key,device,employee_id,first_seen,last_seen,items) VALUES(?,?,?,?,?,1)',(key,model,None,now,now))
   return boss,key
  return boss,''

 def product_key(self,redirect):
  """从 shareRedirect 提取抖音商品ID，用于同一商品跨短链去重。"""
  if not redirect:return ''
  try:
   from urllib.parse import urlparse,parse_qs
   q=parse_qs(urlparse(redirect).query)
   pk=(q.get('product_id') or [''])[0]
   if not pk:
    pk=(q.get('id') or [''])[0]
   return re.sub(r'[^0-9]','',pk)
  except Exception:
   return ''

 def ingest_collector(self,db,payload,auth='',device='',client_ip=''):
  """解析爱上货的无障碍上报：selected 是当前规格，nodes 里含「实付价」。"""
  state=payload['states'][0] if payload.get('states') else {}
  raw=str(payload.get('sourceUrl') or '')
  redirect=str(payload.get('shareRedirect') or '')
  # 整店采集时 ShopWalker 会带上当前店铺名；单品采集没有则为空
  shop=str(payload.get('shopName') or payload.get('shop_name') or '').replace('\u200b','').strip()[:60]
  urls=self.urls(raw) or self.urls(redirect)
  if not urls:return {'added':0,'updated':0,'skipped':[],'records':0,'message':'未识别的采集内容'}
  url=urls[0]
  title=self.title_for(raw,url) if raw else ''
  for junk in ('长按复制','复制打开抖音','看看','此条消息','打开抖音搜索','查看商品详情','复制此链接'):
   title=title.split(junk)[0]
  title=re.sub(r'[:：]\s*\d{1,2}(am|pm)?\s*$','',title.strip())
  title=title.strip(' ·|，,、。')[:120]
  # 从 shareRedirect 的 goods_detail 补全标题/销量/价格/图片
  goods=self.goods_detail(redirect)
  if not title and goods.get('title'):title=goods['title'][:120]
  specs=state.get('selected') or []
  spec=str(specs[0]) if specs else ''
  price=None
  for node in (state.get('nodes') or []):
   blob=str(node.get('desc') or '')+' '+str(node.get('text') or '')
   found=re.search(r'实付价\s*¥?\s*([0-9]+(?:\.[0-9]{1,2})?)',blob) or re.search(r'¥\s*([0-9]+\.[0-9]{1,2})',blob)
   if found:
    try:
     price=int(round(float(found.group(1))*100));break
    except ValueError:
     pass
  # 屏幕没读到价就用分享链里的价格区间（单位分）
  gmin=goods.get('min_price');gmax=goods.get('max_price')
  if price is None and isinstance(gmin,int):price=gmin
  # meta_json：销量/图片/店铺名，前端按 meta.sales / meta.image / meta.shop 展示
  meta={}
  if isinstance(goods.get('sales'),int):meta['sales']=goods['sales']
  if goods.get('image'):meta['image']=goods['image']
  if shop:meta['shop']=shop
  skus=[]
  if spec:skus.append({'spec':spec,'price_cents':price})
  elif price is not None:skus.append({'spec':'默认','price_cents':price})
  actor=devkey=None
  if client_ip:
   db.execute('INSERT INTO collector_ips(ip,employee_id,last_seen) VALUES(?,NULL,?) ON CONFLICT(ip) DO UPDATE SET last_seen=excluded.last_seen',
              (client_ip,self.ops.clock()))
   hit=db.execute('SELECT employee_id FROM collector_ips WHERE ip=?',(client_ip,)).fetchone()
   if hit and hit['employee_id']:actor=hit['employee_id']
  if actor is None:actor,devkey=self.device_employee(db,auth,device)
  if devkey is None:
   import hashlib
   devkey=hashlib.sha256((auth or 'anonymous').encode()).hexdigest()[:16] if auth else ''
  now=self.ops.clock()
  hits=self.brand_hits(db,(title+' '+url).strip())
  flagged=json.dumps(hits,ensure_ascii=False) if hits else ''
  pkey=self.product_key(redirect)
  row=None
  if pkey:
   row=db.execute('SELECT id,sku_json,meta_json FROM selection_items WHERE product_key=?',(pkey,)).fetchone()
  if not row:
   row=db.execute('SELECT id,sku_json,meta_json FROM selection_items WHERE url=?',(url,)).fetchone()
  if row:
   merged={}
   try:
    for x in json.loads(row['sku_json'] or '[]'):
     if x.get('spec'):merged[x['spec']]=x.get('price_cents')
   except (ValueError,TypeError):
    pass
   for x in skus:
    if x['spec']:merged[x['spec']]=x['price_cents']
   # 本次没读到店铺名时保留旧值，避免单品补采把店铺名冲掉
   if not shop:
    try:
     old=json.loads(row['meta_json'] or '{}')
     if isinstance(old,dict) and old.get('shop'):meta['shop']=old['shop']
    except (ValueError,TypeError):
     pass
   meta_json=json.dumps(meta,ensure_ascii=False) if meta else ''
   values=[v for v in merged.values() if isinstance(v,int)]
   cands=list(values)
   if isinstance(gmax,int) and gmax>0:cands.append(gmax)
   hi=max(cands) if cands else None
   db.execute("UPDATE selection_items SET title=CASE WHEN ?<>'' THEN ? ELSE title END,"
              " sku_json=?,price_cents=?,price_max_cents=?,source='collector',restricted_json=?,device_key=?,"
              " meta_json=?,shop_name=CASE WHEN ?<>'' THEN ? ELSE shop_name END,"
              " product_key=CASE WHEN ?<>'' THEN ? ELSE product_key END,enriched_at=?,updated=? WHERE id=?",
              (title,title,json.dumps([{'spec':k,'price_cents':v} for k,v in merged.items()],ensure_ascii=False),
               min(values) if values else None,hi,flagged,devkey,meta_json,shop,shop,
               pkey,pkey,now,now,row['id']))
   note='（疑似限售：'+'、'.join(h['brand'] for h in hits[:3])+'）' if hits else ''
   return {'added':0,'updated':1,'skipped':[],'records':1,'message':'已更新规格：'+(spec or title[:20])+note}
  meta_json=json.dumps(meta,ensure_ascii=False) if meta else ''
  sid=str(uuid.uuid4());iid=str(uuid.uuid4())
  values=[x['price_cents'] for x in skus if isinstance(x.get('price_cents'),int)]
  cands=list(values)
  if isinstance(gmax,int) and gmax>0:cands.append(gmax)
  hi=max(cands) if cands else None
  db.execute('INSERT INTO selection_submissions(id,actor,raw,created,recognized) VALUES(?,?,?,?,1)',
             (sid,actor,raw or url,now))
  db.execute("INSERT INTO selection_items(id,url,submission_id,created,available,title,price_cents,"
             "price_max_cents,sku_json,source,restricted_json,device_key,device_ip,meta_json,product_key,shop_name,enriched_at,updated) "
             "VALUES(?,?,?,?,1,?,?,?,?,'collector',?,?,?,?,?,?,?,?)",
             (iid,url,sid,now,title,min(values) if values else None,hi,
              json.dumps(skus,ensure_ascii=False),flagged,devkey,client_ip,meta_json,pkey,shop,now,now))
  db.execute('INSERT OR IGNORE INTO selection_submission_items VALUES(?,?)',(sid,iid))
  note='（疑似限售：'+'、'.join(h['brand'] for h in hits[:3])+'）' if hits else ''
  return {'added':1,'updated':0,'skipped':[],'records':1,'message':'已入库：'+(spec or title)[:24]+note}

 def collector_records(self,payload):
  """从任意上报结构里找出商品记录：含抖音链接的字典为一条记录。"""
  found=[]
  def urls_in(text):
   return self.urls(text) if isinstance(text,str) else []
  def pick(node,keys):
   for k,v in node.items():
    if any(t in str(k).lower() for t in keys) and isinstance(v,(str,int,float)) and str(v).strip()!='':
     return v
   return None
  def price_of(node,key):
   v=pick(node,key)
   if v is None:return None
   try:
    text=re.sub(r'[^0-9.]','',str(v));value=float(text)
    return int(round(value*100)) if value<100000 else int(value)
   except (ValueError,TypeError):return None
  def walk(node):
   if isinstance(node,dict):
    url=None
    for k,v in node.items():
     if isinstance(v,str):
      hit=urls_in(v)
      if hit:url=hit[0];break
    if url:
     skus=[]
     for k,v in node.items():
      if 'sku' in str(k).lower() or 'spec' in str(k).lower():
       if isinstance(v,list):
        for item in v:
         if not isinstance(item,dict):continue
         name=pick(item,['name','title','spec','specs','value'])
         price=price_of(item,['price','amount'])
         if name or price:skus.append({'spec':str(name or ''),'price_cents':price})
     found.append({'url':url,
                   'title':str(pick(node,['title','name','goods_name','product_name']) or ''),
                   'price_cents':price_of(node,['price','amount']),
                   'skus':skus})
     return
    for v in node.values():walk(v)
   elif isinstance(node,list):
    for v in node:walk(v)
  walk(payload)
  return found

 def brand_hits(self,db,raw):
  # 1) 剔除 URL：分享链接里的字母片段不算品牌描述
  # 2) 剔除噪声品牌：平台名、纯数字、两位字母（实测会命中日期/分享码，如 28、AN、EO）
  text=re.sub(r'https?://[^\s<>"\'，。；、）]+','',raw).lower()
  hits=[]
  for brand,kind in db.execute('SELECT brand,kind FROM brand_restrictions'):
   name=brand.strip(); b=name.lower()
   if len(b)<2 or name in self.NOISE:continue
   if re.fullmatch(r'[0-9.\-/：:+]+',b):continue
   if b.isascii():
    if len(b)<3:continue
    if re.search(r'(?<![a-z0-9])'+re.escape(b)+r'(?![a-z0-9])',text):hits.append({'brand':name,'kind':kind})
   elif b in text:hits.append({'brand':name,'kind':kind})
  return hits

 def event(self,db,batch,uid,action,detail=None):
  db.execute('INSERT INTO selection_events(batch_id,actor,action,detail,created) VALUES(?,?,?,?,?)',(batch,uid,action,json.dumps(detail or {},ensure_ascii=False),self.ops.clock()))

 def tick(self,db,stale_hours=2):
  """领取后超过 stale_hours 既没复制也没撤销的批次，自动放回待领取池。
  原先没有回收机制：员工领了不用，这几条链接就一直被占着，池子会被慢慢吃空。"""
  now=self.ops.clock();cutoff=now-stale_hours*3600
  stale=db.execute("SELECT id FROM selection_batches WHERE copied IS NULL AND cancelled IS NULL AND created<?",(cutoff,)).fetchall()
  for b in stale:
   items=[r['item_id'] for r in db.execute('SELECT item_id FROM selection_batch_items WHERE batch_id=? AND active=1',(b['id'],))]
   if not items:continue
   db.execute('UPDATE selection_batch_items SET active=0 WHERE batch_id=?',(b['id'],))
   for item in items:db.execute('UPDATE selection_items SET available=1 WHERE id=?',(item,))
   db.execute('UPDATE selection_batches SET cancelled=? WHERE id=?',(now,b['id']))
   self.event(db,b['id'],0,'expire',{'items':len(items),'hours':stale_hours})

 def get(self,db,user,boss):
  scope='' if boss else ' WHERE b.employee_id=?'
  params=() if boss else (user['id'],)
  batches=[]
  expired_ids={e['batch_id'] for e in db.execute("SELECT batch_id FROM selection_events WHERE action='expire' AND batch_id IS NOT NULL")}
  raw_batches=[]
  for r in db.execute('SELECT b.* FROM selection_batches b'+scope+' ORDER BY b.created DESC LIMIT 100',params):
   if not boss and r['shop_id'] is not None:
    try:self.ops.business.shop(db,r['shop_id'],user['id'],False)
    except self.ops.Error:continue
   b=dict(r);b['expired']=r['id'] in expired_ids;b['items']=[];raw_batches.append(b)
  if raw_batches:
   bids=[b['id'] for b in raw_batches]
   ph=','.join('?' for _ in bids)
   by_batch={}
   for x in db.execute('SELECT bi.batch_id,i.id,i.url,i.title,i.price_cents,i.price_max_cents,i.sku_json,i.meta_json,i.restricted_json,i.source,i.issue_json,i.deleted_at FROM selection_items i JOIN selection_batch_items bi ON bi.item_id=i.id WHERE bi.batch_id IN ('+ph+') ORDER BY i.created,i.id',bids):
    d=dict(x);bid_k=d.pop('batch_id');by_batch.setdefault(bid_k,[]).append(d)
   for b in raw_batches:
    b['items']=by_batch.get(b['id'],[])
  batches=raw_batches
  avail="SELECT count(*) FROM selection_items i WHERE i.available=1 AND i.deleted_at IS NULL AND COALESCE(i.restricted_json,'')='' AND COALESCE(i.issue_json,'')='' AND NOT EXISTS(SELECT 1 FROM selection_batch_items bi WHERE bi.item_id=i.id AND bi.active=1)"
  if boss:
   available=db.execute(avail).fetchone()[0]
  else:
   owners={user['id']}|set(self.ops.base.config['supervisor_ids'])
   available=db.execute(avail+' AND i.submission_id IN (SELECT id FROM selection_submissions WHERE actor IN ('+','.join(str(int(x)) for x in owners)+'))').fetchone()[0]
  pending=[dict(r) for r in db.execute('SELECT id,raw,created FROM selection_submissions WHERE recognized=0'+('' if boss else ' AND actor=?')+' ORDER BY created DESC LIMIT 100',params)]
  totals=None;stats=[];shops=[]
  if boss:
   collected=db.execute('SELECT count(*) FROM selection_items').fetchone()[0]
   claimed=db.execute('SELECT count(*) FROM selection_batch_items i JOIN selection_batches b ON b.id=i.batch_id WHERE b.cancelled IS NULL').fetchone()[0]
   totals={'collected':collected,'claimed':claimed,'batches':db.execute('SELECT count(*) FROM selection_batches WHERE cancelled IS NULL').fetchone()[0],
           'listed':db.execute('SELECT count(*) FROM selection_batch_items i JOIN selection_batches b ON b.id=i.batch_id WHERE b.listed IS NOT NULL AND b.cancelled IS NULL AND i.active=1').fetchone()[0]}
   daily={}
   def bucket(uid,when,sid=None):
    day=datetime.fromtimestamp(when,ZoneInfo('Asia/Shanghai')).date().isoformat();key=(uid,day,sid)
    return daily.setdefault(key,{'employee_id':uid,'date':day,'shop_id':sid,'added':0,'duplicates':0,'claimed':0,'copied':0,'batches':0})
   for row in db.execute('SELECT s.actor,s.created,e.detail FROM selection_events e JOIN selection_submissions s ON json_extract(e.detail,\'$.submission_id\')=s.id WHERE e.action=\'submit\''):
    detail=json.loads(row['detail']);entry=bucket(row['actor'],row['created']);entry['added']+=detail.get('added',0);entry['duplicates']+=detail.get('duplicates',0)
   for row in db.execute('SELECT b.*,count(i.item_id) AS items FROM selection_batches b JOIN selection_batch_items i ON i.batch_id=b.id WHERE b.cancelled IS NULL GROUP BY b.id'):
    entry=bucket(row['employee_id'],row['created'],row['shop_id']);entry['claimed']+=row['items'];entry['batches']+=1;entry['copied']+=row['items'] if row['copied'] is not None else 0
   stats=sorted(daily.values(),key=lambda x:(x['date'],x['employee_id']),reverse=True)
   # 已采集店铺汇总：老板一眼看出哪些店铺采过、各采了多少
   shops=[dict(r) for r in db.execute("SELECT shop_name,count(*) AS items,max(created) AS last FROM selection_items WHERE shop_name<>'' GROUP BY shop_name ORDER BY last DESC LIMIT 200")]
  skips=[dict(r) for r in db.execute('SELECT id,raw,matched,created FROM selection_skips'+('' if boss else ' WHERE actor=?')+' ORDER BY created DESC LIMIT 50',params)]
  ips=[]
  if boss:
   for r in db.execute('SELECT ip,employee_id,last_seen FROM collector_ips ORDER BY last_seen DESC LIMIT 20'):
    i=dict(r);i['owner']=None
    if i['employee_id']:
     i['owner']=next((e.get('name') or e.get('username') for e in self.ops.base.config['employees'] if e['id']==i['employee_id']),None)
     if i['owner'] is None and i['employee_id'] in self.ops.base.config['supervisor_ids']:i['owner']='老板（你自己）'
    ips.append(i)
  flagged=[]
  scope='' if boss else (" AND s.actor IN ("+','.join(str(int(x)) for x in ({user['id']}|set(self.ops.base.config['supervisor_ids'])))+')')
  for r in db.execute("SELECT i.id,i.title,i.price_cents,i.url,i.restricted_json,i.created FROM selection_items i "
                      "JOIN selection_submissions s ON s.id=i.submission_id WHERE COALESCE(i.restricted_json,'')<>''"
                      +scope+" ORDER BY i.created DESC LIMIT 100"):
   flagged.append(dict(r))
  accounts=[]
  if boss:
   for r in db.execute('SELECT username,employee_id,token_key,device,first_seen,last_seen FROM collector_accounts ORDER BY last_seen DESC'):
    a=dict(r);a['owner']=None
    if a['employee_id']:
     a['owner']=next((e.get('name') or e.get('username') for e in self.ops.base.config['employees'] if e['id']==a['employee_id']),None)
    accounts.append(a)
  devices=[]
  if boss:
   for r in db.execute('SELECT key,device,employee_id,first_seen,last_seen,items FROM collector_devices ORDER BY last_seen DESC'):
    d=dict(r);d['owner']=None
    if d['employee_id']:
     d['owner']=next((e.get('name') or e.get('username') for e in self.ops.base.config['employees'] if e['id']==d['employee_id']),None)
    devices.append(d)
  issues=[]
  for r in db.execute("SELECT i.id,i.title,i.price_cents,i.price_max_cents,i.url,i.issue_json,i.created,i.updated FROM selection_items i "
                      "JOIN selection_submissions s ON s.id=i.submission_id WHERE i.deleted_at IS NULL AND COALESCE(i.issue_json,'')<>''"
                      +scope+" ORDER BY COALESCE(i.updated,i.created) DESC LIMIT 100"):
   issues.append(dict(r))
  overrides=[dict(r) for r in db.execute('SELECT id,raw,matched,created FROM selection_overrides'+('' if boss else ' WHERE actor=?')+' ORDER BY created DESC LIMIT 50',params)]
  return {'available':available,'batches':batches,'pending':pending,'totals':totals,'stats':stats,'shops':shops,'skips':skips,'overrides':overrides,'devices':devices,'accounts':accounts,'ips':ips,'flagged':flagged,'issues':issues,'note':'领取和复制不代表实际上架成功；实际成功数待核验。'}

 def mutate(self,db,user,boss,path,value):
  uid=user['id'];now=self.ops.clock();parts=path.strip('/').split('/')
  if path=='/selection/submit':
   raw=value.get('text');self.ops.require(isinstance(raw,str) and 0<len(raw.strip())<=30000,'请粘贴不超过30000字的选品内容')
   sid=str(uuid.uuid4())
   total_urls=len(re.findall(r'https?://[^\s<>"\'，。；、）]+',raw))
   urls=self.urls(raw)
   if value.get('decline_restricted'):
    hits=self.brand_hits(db,raw)
    flag=json.dumps(hits,ensure_ascii=False) if hits else ''
    names='、'.join(h['brand'] for h in hits[:3])+('等' if len(hits)>3 else '')
    db.execute('INSERT INTO selection_skips(id,actor,raw,matched,created) VALUES(?,?,?,?,?)',(sid,uid,raw,flag,now))
    return {'skipped':True,'added':0,'duplicates':0,'ignored_links':total_urls,'restricted':hits,'restricted_count':len(hits),'message':'已按你的选择跳过（'+names+'），未入库；已记录'}
   # 逐条切分每条链接对应的文案片段，避免多条同贴时 1 条限售连坐锁死其余正常商品
   lines=raw.splitlines()
   def segment_for(idx, url):
    if len(urls)<=1:return raw
    for ln in lines:
     if url in ln:
      if len(self.urls(ln))==1:return ln
      pos=ln.find(url)
      nxt=re.search(r'https?://',ln[pos+len(url):])
      return ln[pos:pos+len(url)+(nxt.start() if nxt else len(ln))]
    return self.title_for(raw,url)
   db.execute('INSERT INTO selection_submissions(id,actor,raw,created,recognized) VALUES(?,?,?,?,?)',(sid,uid,raw,now,int(bool(urls))));added=duplicates=0
   reusable=[];all_hits=[];flagged_items=0
   for idx,url in enumerate(urls):
    seg=segment_for(idx,url)
    init_title=self.title_for(raw,url)
    item_hits=self.brand_hits(db,seg)
    item_flag=json.dumps(item_hits,ensure_ascii=False) if item_hits else ''
    if item_hits:
     flagged_items+=1
     for h in item_hits:
      if not any(x['brand']==h['brand'] for x in all_hits):all_hits.append(h)
    changed=db.execute('INSERT OR IGNORE INTO selection_items(id,url,submission_id,created,title,restricted_json) VALUES(?,?,?,?,?,?)',(str(uuid.uuid4()),url,sid,now,init_title,item_flag)).rowcount
    added+=changed;duplicates+=1-changed
    item=db.execute('SELECT id FROM selection_items WHERE url=?',(url,)).fetchone()
    db.execute('INSERT OR IGNORE INTO selection_submission_items VALUES(?,?)',(sid,item['id']))
    if not changed and not boss and not any(x['id']==item['id'] for x in reusable):
     ready=db.execute('SELECT 1 FROM selection_batch_items i JOIN selection_batches b ON b.id=i.batch_id WHERE i.item_id=? AND i.active=1 AND b.employee_id=? AND b.copied IS NOT NULL AND b.shop_id IS NOT NULL AND b.cancelled IS NULL',(item['id'],uid)).fetchone()
     if ready:reusable.append({'id':item['id'],'url':url})
   ignored=max(0,total_urls-len(urls))
   self.event(db,None,uid,'submit',{'submission_id':sid,'added':added,'duplicates':duplicates,'ignored_links':ignored,'unrecognized':not bool(urls)})
   fresh=[r['id'] for r in db.execute('SELECT i.id FROM selection_items i WHERE i.submission_id=?',(sid,))]
   self.enrich_async(fresh)
   note=('；其中 '+str(flagged_items)+' 条命中品牌限售，已放入待确认面板') if flagged_items else ''
   return {'added':added,'duplicates':duplicates,'ignored_links':ignored,'unrecognized':not bool(urls),'reusable':reusable,
           'restricted':all_hits,'restricted_count':flagged_items,
           'message':'已保存分享内容'+note+'；不能识别的内容保留待核验'}
  if path=='/selection/reuse-item':
   self.ops.require(not boss,'请使用员工账号操作',403);item=value.get('item_id')
   owners={uid}|set(self.ops.base.config['supervisor_ids'])
   seen=db.execute('SELECT 1 FROM selection_submission_items si JOIN selection_submissions s ON s.id=si.submission_id WHERE si.item_id=? AND s.actor IN ('+','.join(str(int(x)) for x in owners)+')',(item,)).fetchone()
   self.ops.require(seen is not None,'请先收集此商品',403)
   existing=db.execute('SELECT i.batch_id FROM selection_batch_items i JOIN selection_batches b ON b.id=i.batch_id WHERE i.item_id=? AND i.active=1 AND b.employee_id=? AND b.copied IS NOT NULL AND b.shop_id IS NOT NULL AND b.cancelled IS NULL',(item,uid)).fetchone()
   self.ops.require(existing is not None,'商品尚未确认上一批店铺或已重新安排',409)
   db.execute('UPDATE selection_batch_items SET active=0 WHERE batch_id=? AND item_id=?',(existing['batch_id'],item));db.execute('UPDATE selection_items SET available=1 WHERE id=?',(item,));self.event(db,existing['batch_id'],uid,'reuse',{'item_id':item})
   return {'message':'已安排商品再次领取；不代表实际上架成功'}
  if path=='/selection/assign-ip' and not boss:
   self.ops.require(False,'只有老板可以归属采集手机',403)
  if path=='/selection/assign-ip':
   ip=value.get('ip');employee=value.get('employee_id')
   self.ops.require(isinstance(ip,str) and bool(ip),'缺少手机地址',400)
   self.ops.require(type(employee) is int and employee in
                    [e['id'] for e in self.ops.base.config['employees']]+list(self.ops.base.config['supervisor_ids']),
                    '请选择有效员工',400)
   db.execute('INSERT INTO collector_ips(ip,employee_id,last_seen) VALUES(?,?,?) ON CONFLICT(ip) DO UPDATE SET employee_id=excluded.employee_id',
              (ip,employee,self.ops.clock()))
   db.execute('UPDATE selection_submissions SET actor=? WHERE id IN '
              '(SELECT submission_id FROM selection_items WHERE device_ip=?)',(employee,ip))
   return {'message':'已归属，之后这台手机的采集都记在该员工名下'}
  if path=='/selection/assign-account' and not boss:
   self.ops.require(False,'只有老板可以归属采集账号',403)
  if path=='/selection/assign-account':
   name=value.get('username');employee=value.get('employee_id')
   self.ops.require(isinstance(name,str) and bool(name),'缺少账号',400)
   self.ops.require(type(employee) is int and employee in
                    [e['id'] for e in self.ops.base.config['employees']]+list(self.ops.base.config['supervisor_ids']),
                    '请选择有效员工',400)
   db.execute('UPDATE collector_accounts SET employee_id=? WHERE username=?',(employee,name))
   db.execute('UPDATE selection_submissions SET actor=? WHERE id IN '
              '(SELECT submission_id FROM selection_items WHERE device_key IN '
              '(SELECT token_key FROM collector_accounts WHERE username=?) AND device_key<>\'\')',(employee,name))
   return {'message':'该账号之后的采集都会归到此员工'}
  if path=='/selection/assign-device' and not boss:
   self.ops.require(False,'只有老板可以认领采集设备',403)
  if path=='/selection/assign-device':
   key=value.get('key');employee=value.get('employee_id')
   self.ops.require(isinstance(key,str) and bool(key),'缺少设备标识',400)
   self.ops.require(type(employee) is int and employee in
                    [e['id'] for e in self.ops.base.config['employees']]+list(self.ops.base.config['supervisor_ids']),
                    '请选择有效员工',400)
   db.execute('UPDATE collector_devices SET employee_id=? WHERE key=?',(employee,key))
   db.execute('UPDATE selection_submissions SET actor=? WHERE id IN (SELECT submission_id FROM selection_items WHERE device_key=?)',(employee,key))
   return {'message':'已归属该设备上传的选品'}
  if path=='/selection/clear-flag':
   item=value.get('item_id');self.ops.require(isinstance(item,str),'缺少商品编号',400)
   row=db.execute('SELECT i.restricted_json,i.title,i.url,s.actor FROM selection_items i JOIN selection_submissions s ON s.id=i.submission_id WHERE i.id=?',(item,)).fetchone()
   self.ops.require(row is not None,'商品不存在',404)
   owners={uid}|set(self.ops.base.config['supervisor_ids'])
   self.ops.require(boss or row['actor'] in owners,'只能确认自己收集的品',403)
   if row['restricted_json']:
    db.execute('INSERT INTO selection_overrides(id,actor,raw,matched,created) VALUES(?,?,?,?,?)',(str(uuid.uuid4()),str(uid),(row['title'] or row['url'] or '')[:200],row['restricted_json'],now))
   db.execute("UPDATE selection_items SET restricted_json='' WHERE id=?",(item,))
   return {'message':'已标记为可售并放进选品库'}
  if path=='/selection/flag-decline':
   item=value.get('item_id');self.ops.require(isinstance(item,str),'缺少商品编号',400)
   row=db.execute('SELECT i.restricted_json,i.url,s.raw,s.actor FROM selection_items i JOIN selection_submissions s ON s.id=i.submission_id WHERE i.id=?',(item,)).fetchone()
   self.ops.require(row is not None,'商品不存在',404)
   owners={uid}|set(self.ops.base.config['supervisor_ids'])
   self.ops.require(boss or row['actor'] in owners,'只能确认自己收集的品',403)
   db.execute('INSERT INTO selection_skips(id,actor,raw,matched,created) VALUES(?,?,?,?,?)',(str(uuid.uuid4()),uid,row['raw'] or row['url'] or '',row['restricted_json'],now))
   db.execute("UPDATE selection_items SET restricted_json='',available=0 WHERE id=?",(item,))
   return {'message':'已记录跳过，不再出现在待确认面板'}
  if path=='/selection/claim':
   self.ops.require(not boss,'请使用员工账号领取')
   owners={uid}|set(self.ops.base.config['supervisor_ids'])
   rows=db.execute("SELECT i.id FROM selection_items i WHERE i.available=1 "
                        "AND i.deleted_at IS NULL AND COALESCE(i.issue_json,'')='' "
                        "AND COALESCE(i.restricted_json,'')='' "
                        "AND NOT EXISTS(SELECT 1 FROM selection_batch_items bi WHERE bi.item_id=i.id AND bi.active=1) "
                        "AND i.submission_id IN (SELECT id FROM selection_submissions WHERE actor IN ("+
                        ','.join(str(int(x)) for x in owners)+")) ORDER BY "
                        "CASE WHEN json_valid(i.meta_json) THEN COALESCE(CAST(json_extract(i.meta_json,'$.sales') AS INTEGER),-1) ELSE -1 END DESC,"
                        "i.created,i.id LIMIT 5").fetchall()
   self.ops.require(bool(rows),'暂无可领取的品。可在上方粘贴抖音分享文字收集，保存后即可领取；老板收集的品所有人也可领',409);bid=str(uuid.uuid4())
   db.execute('INSERT INTO selection_batches(id,employee_id,created) VALUES(?,?,?)',(bid,uid,now))
   db.executemany('INSERT INTO selection_batch_items(batch_id,item_id) VALUES(?,?)',[(bid,r['id']) for r in rows]);db.executemany('UPDATE selection_items SET available=0 WHERE id=?',[(r['id'],) for r in rows]);self.event(db,bid,uid,'claim',{'count':len(rows)})
   return {'id':bid,'count':len(rows)}
  if len(parts)==3 and parts[0]=='selection':
   bid,action=parts[1:];row=db.execute('SELECT * FROM selection_batches WHERE id=?',(bid,)).fetchone()
   self.ops.require(row is not None,'批次不存在',404);self.ops.require(boss or row['employee_id']==uid,'无权操作此批次',403);self.ops.require(row['cancelled'] is None,'批次已撤销',409)
   if not boss and row['shop_id'] is not None:self.ops.business.shop(db,row['shop_id'],uid,False)
   if action=='copied':
    self.ops.require(not boss,'请使用员工账号操作',403)
    if row['copied'] is None:db.execute('UPDATE selection_batches SET copied=? WHERE id=?',(now,bid));self.event(db,bid,uid,'copied')
    return {'message':'已记录复制；不代表实际成功上架'}
   if action=='shop':
    self.ops.require(not boss,'请使用员工账号操作',403)
    sid=value.get('shop_id');self.ops.business.shop(db,sid,uid,False,True)
    db.execute('UPDATE selection_batches SET shop_id=?,confirmed=? WHERE id=?',(sid,now,bid));self.event(db,bid,uid,'shop',{'before':row['shop_id'],'after':sid})
    return {'message':'已确认目标店铺；不代表实际成功上架'}
   if action=='listed':
    self.ops.require(not boss,'请使用员工账号操作',403);self.ops.require(row['copied'] is not None and row['shop_id'] is not None,'请先复制链接并确认店铺',409)
    if row['listed'] is None:
     db.execute('UPDATE selection_batches SET listed=?,listed_by=? WHERE id=?',(now,uid,bid));self.event(db,bid,uid,'listed',{'shop_id':row['shop_id']})
    return {'message':'已记录这批链接用于上架；平台实际成功数仍需人工核实'}
   if action=='cancel':
    if row['copied'] is not None:self.ops.require(value.get('unused_confirmed') is True and isinstance(value.get('reason'),str) and bool(value['reason'].strip()) and len(value['reason'])<=500,'已复制的批次请先确认未用于上货并填写原因',409)
    db.execute('UPDATE selection_batches SET cancelled=? WHERE id=?',(now,bid));db.execute('UPDATE selection_items SET available=1 WHERE id IN (SELECT item_id FROM selection_batch_items WHERE batch_id=? AND active=1)',(bid,));db.execute('UPDATE selection_batch_items SET active=0 WHERE batch_id=?',(bid,));self.event(db,bid,uid,'cancel',{'reason':value.get('reason',''),'copied':row['copied'] is not None})
    return {'message':'已撤销未复制批次'}
   if action=='reuse':
    self.ops.require(row['copied'] is not None and row['shop_id'] is not None,'请先复制并确认本批店铺',409)
    item=value.get('item_id');record=db.execute('SELECT active FROM selection_batch_items WHERE batch_id=? AND item_id=?',(bid,item)).fetchone()
    self.ops.require(record is not None and record['active']==1,'该商品已退回待领取或不属于本批',409)
    db.execute('UPDATE selection_batch_items SET active=0 WHERE batch_id=? AND item_id=?',(bid,item));db.execute('UPDATE selection_items SET available=1 WHERE id=?',(item,));self.event(db,bid,uid,'reuse',{'item_id':item})
    return {'message':'已安排该链接重新领取；不代表实际成功上架'}
  if path=='/selection/match-urls':
   raw_urls=value.get('urls')
   self.ops.require(isinstance(raw_urls,list) and len(raw_urls)<=100,'请提供不超过100条链接',400)
   matches={}
   for raw_u in raw_urls:
    if not isinstance(raw_u,str) or not raw_u.strip():continue
    cands=[raw_u.strip()]
    cands.extend(u for u in self.urls(raw_u) if u not in cands)
    row=None
    for u in cands:
     row=db.execute('SELECT id,url,title,price_cents,price_max_cents,sku_json,issue_json,deleted_at FROM selection_items WHERE url=?',(u,)).fetchone()
     if row:break
    if row:matches[raw_u.strip()]=dict(row)
   return {'matches':matches}
  if len(parts)==4 and parts[0]=='selection' and parts[1]=='item':
   item_id,action=parts[2],parts[3]
   row=db.execute('SELECT i.id,i.title,i.url,i.issue_json,i.deleted_at,s.actor FROM selection_items i JOIN selection_submissions s ON s.id=i.submission_id WHERE i.id=?',(item_id,)).fetchone()
   self.ops.require(row is not None,'商品不存在',404)
   owners={uid}|set(self.ops.base.config['supervisor_ids'])
   claimed_by_me=db.execute('SELECT 1 FROM selection_batch_items bi JOIN selection_batches b ON b.id=bi.batch_id WHERE bi.item_id=? AND b.employee_id=?',(item_id,uid)).fetchone() is not None
   self.ops.require(boss or row['actor'] in owners or claimed_by_me,'无权操作此商品',403)
   if action=='flag-issue':
    reason=str(value.get('reason') or '').strip()[:200]
    detail=str(value.get('detail') or '').strip()[:500]
    batch_id=str(value.get('batch_id') or '').strip()[:64] or None
    self.ops.require(bool(reason),'请填写问题原因',400)
    reporter_name=user.get('name') or user.get('username') or str(uid)
    issue={'reason':reason,'detail':detail,'reporter_id':uid,'reporter':reporter_name,'batch_id':batch_id,'created':now}
    db.execute('UPDATE selection_items SET issue_json=?,available=0,updated=? WHERE id=?',(json.dumps(issue,ensure_ascii=False),now,item_id))
    self.event(db,batch_id,uid,'flag_issue',{'item_id':item_id,'reason':reason,'detail':detail})
    return {'id':item_id,'issue':issue,'message':'已标记为问题品，待员工或老板决定是否删除'}
   if action=='resolve-issue':
    decision=str(value.get('action') or '').strip()
    self.ops.require(decision in ('delete','restore'),'请选择 delete 或 restore',400)
    if decision=='delete':
     db.execute('UPDATE selection_items SET deleted_at=?,deleted_by=?,available=0,updated=? WHERE id=?',(now,uid,now,item_id))
     db.execute('UPDATE selection_batch_items SET active=0 WHERE item_id=? AND active=1',(item_id,))
     self.event(db,None,uid,'delete_issue_item',{'item_id':item_id})
     return {'id':item_id,'action':'delete','message':'已从选品库删除该问题品'}
    db.execute("UPDATE selection_items SET issue_json='',deleted_at=NULL,deleted_by=NULL,available=1,updated=? WHERE id=?",(now,item_id))
    db.execute('UPDATE selection_batch_items SET active=0 WHERE item_id=? AND active=1',(item_id,))
    self.event(db,None,uid,'restore_issue_item',{'item_id':item_id})
    return {'id':item_id,'action':'restore','message':'已清除问题标记并放回待领取池'}
  raise self.ops.Error('选品接口不存在',404)
