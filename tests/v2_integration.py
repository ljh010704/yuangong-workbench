"""HTTP checks only for the isolated dry-run workbench on 3460."""
import json
from pathlib import Path
import time
from urllib.request import Request,urlopen
from urllib.error import HTTPError,URLError
import uuid

ROOT=Path(__file__).resolve().parents[1];BASE='http://127.0.0.1:3460';accounts=json.loads((ROOT/'runtime/accounts.json').read_text());tokens={};checks=[]
def call(role,path,value=None):
 headers={'Authorization':'Bearer '+tokens[role]} if role in tokens else {}
 if value is not None:headers.update({'Content-Type':'application/json','Idempotency-Key':str(uuid.uuid4())})
 try:r=urlopen(Request(BASE+path,headers=headers,data=json.dumps(value).encode() if value is not None else None),timeout=10)
 except HTTPError as e:r=e
 raw=r.read()
 try:data=json.loads(raw)
 except ValueError:data=None
 return r.status,data

def ok(role,path,value=None):
 status,data=call(role,path,value);assert status==200,(status,path);return data

def wait(fn):
 for _ in range(40):
  result=fn()
  if result:return result
  time.sleep(.2)
 raise AssertionError('状态等待超时')

def check(name,value):
 checks.append({'name':name,'pass':bool(value)});print(('PASS 'if value else'FAIL ')+name,flush=True);assert value,name

for role,a in accounts.items():tokens[role]=ok(None,'/api/v1/login',{k:a[k] for k in ['username','password']})['token']
path='/api/v1/ops';channel=ok('boss',path+'/notification-channel')
check('仅本机模拟模式，没有真实PushPlus请求',channel['mode']=='dry_run' and channel['totals']['attempts']==0)
check('状态接口不暴露令牌或绑定秘密','token' not in json.dumps(channel).lower())
check('员工不能恢复老板通知配置',call('employee',path+'/notification-channel/resume',{'user_id':1,'verified':True})[0]==403)
check('配置文件无法通过网页读取',call('boss','/runtime/notifications.json')[0]!=200)
boot=ok('boss',path+'/bootstrap');tid=ok('boss',path+'/tasks',{'title':'【V2联调】微信模拟流程','instructions':'仅验证站内与模拟微信状态，不操作真实订单。','employee_id':2,'shop_ids':[s['id'] for s in boot['shops']],'urgent':True})['id']
wait(lambda:any(r['notification_id'] for r in ok('boss',path+'/notification-channel')['records'] if r['status']=='dry_run'))
notice=next(n for n in ok('employee',path+'/bootstrap')['notifications'] if n['task_id']==tid and n['kind']=='dispatch')
wait(lambda:next((n for n in ok('employee',path+'/bootstrap')['notifications'] if n['id']==notice['id'] and '模拟完成' in n['wechat_label']),None))
check('派单在实际HTTP中进入模拟微信队列',True)
ok('employee',path+'/notifications/'+notice['id']+'/ack',{})
ok('employee',path+'/tasks/'+tid+'/problem',{'kind':'help','urgent':True,'summary':'【V2联调】模拟紧急故障','detail':{'description':'模拟，不涉及客户信息'}})
r=next(r for r in ok('boss',path+'/bootstrap')['requests'] if r['task_id']==tid and r['status']=='pending')
wait(lambda:any(n['request_id']==r['id'] and '模拟完成' in n['wechat_label'] for n in ok('boss',path+'/bootstrap')['notifications']))
check('紧急求助路由到老板模拟队列',True)
ok('boss',path+'/requests/'+r['id']+'/reply',{'decision':'reply','note':'【V2联调】模拟回复，继续核对流程'})
reply=wait(lambda:next((n for n in ok('employee',path+'/bootstrap')['notifications'] if n['task_id']==tid and n['kind']=='reply' and '模拟完成' in n['wechat_label']),None))
check('老板回复路由到员工模拟队列',True)
ok('employee',path+'/notifications/'+reply['id']+'/ack',{})
check('收到确认仍独立于模拟发送状态',next(n for n in ok('employee',path+'/bootstrap')['notifications'] if n['id']==reply['id'])['confirmed_at'] is not None)
ok('employee',path+'/tasks/'+tid+'/complete',{})
r=next(r for r in ok('boss',path+'/bootstrap')['requests'] if r['task_id']==tid and r['kind']=='completion')
ok('boss',path+'/requests/'+r['id']+'/reply',{'decision':'approve','note':'【V2联调】模拟验收完成'})
completion_ids={n['id'] for role in ('boss','employee') for n in ok(role,path+'/bootstrap')['notifications'] if n['request_id']==r['id']}
wechat_ids={n['notification_id'] for n in ok('boss',path+'/notification-channel')['records']}
check('普通完成保留老板验收且不向老板发微信',next(t for t in ok('boss',path+'/bootstrap')['tasks'] if t['id']==tid)['status']=='completed' and not completion_ids.intersection(wechat_ids))
check('员工只能看到自己的微信记录',all(r['user_id']==2 for r in ok('employee',path+'/notification-channel')['records']))
check('流程结束仍未调用真实第三方发送',ok('boss',path+'/notification-channel')['totals']['attempts']==0)
(ROOT/'evidence/v2/http_results.json').write_text(json.dumps(checks,ensure_ascii=False,indent=2))
print(str(len(checks))+' V2 HTTP checks passed')
