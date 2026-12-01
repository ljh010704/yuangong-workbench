#!/usr/bin/env python3
"""HTTP/Vikunja integration checks for the isolated port 3460 only."""
import json
from pathlib import Path
import subprocess
import time
from urllib.request import Request,urlopen
from urllib.error import HTTPError,URLError
import uuid

ROOT=Path(__file__).resolve().parents[1];BASE='http://127.0.0.1:3460/api/v1';accounts=json.loads((ROOT/'runtime/accounts.json').read_text());tokens={};checks=[]
def call(role,method,path,payload=None,key=None):
 headers={}
 if role in tokens:headers['Authorization']='Bearer '+tokens[role]
 if key:headers['Idempotency-Key']=key
 data=None
 if payload is not None:data=json.dumps(payload).encode();headers['Content-Type']='application/json'
 try:r=urlopen(Request(BASE+path,data=data,headers=headers,method=method),timeout=20)
 except HTTPError as e:r=e
 return r.status,json.loads(r.read())
def ok(role,method,path,payload=None,key=None):
 status,value=call(role,method,path,payload,key);assert 200<=status<300,(path,status,value);return value
def post(role,path,payload,key=None):return ok(role,'POST','/ops'+path,payload,key or str(uuid.uuid4()))
def check(name,condition,detail=''):
 checks.append({'name':name,'pass':bool(condition),'detail':detail});(ROOT/'integration_results.json').write_text(json.dumps(checks,ensure_ascii=False,indent=2));print(('PASS 'if condition else'FAIL ')+name,flush=True);assert condition,(name,detail)
def wait(fn):
 for _ in range(60):
  value=fn()
  if value:return value
  time.sleep(.2)
 raise AssertionError('wait timed out')
for role,a in accounts.items():tokens[role]=ok(None,'POST','/login',{k:a[k]for k in ['username','password']})['token']
boot=ok('boss','GET','/ops/bootstrap');shops=[s['id']for s in boot['shops']]
check('真实后端认证与老板/员工角色',boot['me']['boss'] and not ok('employee','GET','/ops/bootstrap')['me']['boss'])
status,_=call('employee','POST','/ops/tasks',{'title':'越权'},str(uuid.uuid4()));check('员工不能派单',status==403)
status,_=call('boss','POST','/ops/tasks',{});check('写入必须带幂等键',status==400)
key=str(uuid.uuid4());payload={'title':'【联调】ABC订单巡检','instructions':'检查三店订单、客服与履约异常。模拟数据，不操作真实店铺。','employee_id':2,'shop_ids':shops,'urgent':True}
a=post('boss','/tasks',payload,key);b=post('boss','/tasks',payload,key);tid=a['id'];check('同一次派单重传返回同一任务',a==b)
task=wait(lambda:next((t for t in ok('employee','GET','/ops/bootstrap')['tasks'] if t['id']==tid and t['engine_id']),None));eid=task['engine_id'];check('经官方API创建和指派Vikunja任务',2 in[a['id']for a in ok('boss','GET',f'/tasks/{eid}')['assignees']])
status,_=call('employee','POST',f'/tasks/{eid}',{'title':'绕过','done':True});check('原始API不能绕过老板验收',status==403)
post('employee','/tasks/'+tid+'/problem',{'kind':'approval','summary':'【联调】商品利润不足，申请核价','detail':{'product_name':'模拟坚果组合','sku':'DEMO-001','employee_advice':'核查广告费用后再决定','costs':{'sale_price':'19.80','purchase_cost':'12.40','platform_fee':'.80','fulfillment_cost':'2.40','advertising_cost':None}}})
r=next(r for r in ok('boss','GET','/ops/bootstrap')['requests'] if r['task_id']==tid and r['status']=='pending')
status,_=call('employee','POST','/ops/requests/'+r['id']+'/reply',{'decision':'approve','note':'越权'},str(uuid.uuid4()));check('员工无法审批',status==403)
status,_=call('boss','POST','/ops/requests/'+r['id']+'/reply',{'decision':'approve','note':'未查看'},str(uuid.uuid4()));check('商品详情门槛在服务端强制',status==403)
full=ok('boss','GET','/ops/requests/'+r['id']);check('完整信息与未核实成本可区分',full['detail']['costs']['advertising_cost']is None and 'history'in full)
post('boss','/requests/'+r['id']+'/reply',{'decision':'approve','note':'先核查广告成本，不自动改价','view_token':full['view_token']})
n=wait(lambda:next((n for n in ok('employee','GET','/ops/bootstrap')['notifications'] if n['request_id']==r['id'] and n['kind']=='reply' and n['available_at']),None))
check('老板回复产生关联员工消息',n['body']=='先核查广告成本，不自动改价')
post('employee','/notifications/'+n['id']+'/ack',{});check('员工收到确认后可继续处理',ok('employee','GET','/ops/tasks/'+tid)['task']['status']=='active')
complete_key=str(uuid.uuid4());post('employee','/tasks/'+tid+'/complete',{},complete_key);post('employee','/tasks/'+tid+'/complete',{},complete_key)
check('员工完成只进入待验收，不直接完成引擎任务',not ok('boss','GET',f'/tasks/{eid}')['done'])
r=next(r for r in ok('boss','GET','/ops/bootstrap')['requests']if r['task_id']==tid and r['kind']=='completion')
replykey=str(uuid.uuid4());post('boss','/requests/'+r['id']+'/reply',{'decision':'approve','note':'模拟结果验收通过'},replykey);post('boss','/requests/'+r['id']+'/reply',{'decision':'approve','note':'模拟结果验收通过'},replykey)
wait(lambda:ok('boss','GET',f'/tasks/{eid}')['done']);check('老板验收后同步引擎完成',True)
history=ok('boss','GET','/ops/tasks/'+tid)['events'];check('重传未重复完成或审批事件',sum(e['action']=='complete'for e in history)==1 and sum(e['action']=='approve'for e in history)==1)
for days in [1,7,14,30]:check(f'{days}天自动统计实际HTTP可用',len(ok('boss','GET','/ops/reports?days='+str(days))['daily'])==days)
before=len(history);subprocess.run(['systemctl','--user','restart','douyin-pilot'],check=True)
for _ in range(50):
 try:
  restored=ok('boss','GET','/ops/tasks/'+tid);break
 except (URLError,ConnectionError):time.sleep(.1)
check('服务重启后状态和审计保留',restored['task']['status']=='completed'and len(restored['events'])==before)
check('没有宣称真实手机推送已接通',not ok('employee','GET','/ops/bootstrap')['push']['configured'])
for path in ['/tasks','/projects','/users','/tokens']:
    status,_=call('employee','GET',path);check('员工不能通过原始读取接口越权-'+path,status==403)
import sys
sys.path.insert(0,str(ROOT/'app'));from gateway import Policy
cfg=json.loads((ROOT/'runtime/app.json').read_text());auth=json.loads(Path(cfg['engine_auth_file']).read_text());policy=Policy(cfg)
check('后台使用独立API凭据而非短期登录令牌',auth.get('kind')=='api_token')
status,_,_=policy.upstream('GET','/api/v1/tokens',{'Authorization':'Bearer '+auth['token']})
check('同步凭据不具备凭据管理权限',status in (401,403),{'status':status})
status,_,_=policy.upstream('GET','/api/v1/tasks',{'Authorization':'Bearer '+auth['token']})
check('同步凭据可继续访问任务引擎',status==200)
print(str(len(checks))+' integration checks passed')
