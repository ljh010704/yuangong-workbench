"""End-to-end checks through localhost HTTPS with trusted chain and real domain SNI."""
import hashlib
import http.client
import json
from pathlib import Path
import socket
import ssl
import sys
import subprocess
import time
import uuid

ROOT=Path(__file__).resolve().parents[1];DOMAIN='your-domain.duckdns.org';LAN='--lan' in sys.argv;TARGET='192.168.1.10' if LAN else '127.0.0.1';accounts=json.loads((ROOT/'runtime/accounts.json').read_text());tokens={};checks=[]
class LocalHTTPS(http.client.HTTPSConnection):
    def connect(self):
        raw=socket.create_connection((TARGET,3443),timeout=10)
        self.sock=self._context.wrap_socket(raw,server_hostname=self.host)
def check(name,value):
    checks.append({'name':name,'pass':bool(value)});print(('PASS ' if value else 'FAIL ')+name,flush=True);assert value,name

def call(role,method,path,value=None,key=None):
    conn=LocalHTTPS(DOMAIN,3443,context=ssl.create_default_context(),timeout=10)
    headers={'Authorization':'Bearer '+tokens[role]} if role in tokens else {}
    if value is not None:headers.update({'Content-Type':'application/json','Idempotency-Key':key or str(uuid.uuid4())})
    try:
        conn.request(method,path,body=json.dumps(value).encode() if value is not None else None,headers=headers)
        response=conn.getresponse();body=response.read();status=response.status
        try:data=json.loads(body)
        except ValueError:data=body.decode(errors='replace')
        return status,data
    finally:conn.close()

def ok(role,method,path,value=None,key=None):
    status,value=call(role,method,path,value,key);assert 200<=status<300,(path,status);return value

def post(role,path,value):return ok(role,'POST','/api/v1/ops'+path,value)
def boot(role):return ok(role,'GET','/api/v1/ops/bootstrap')
def wait(fn):
    for _ in range(40):
        value=fn()
        if value:return value
        time.sleep(.2)
    raise AssertionError('HTTPS state did not settle')

context=ssl.create_default_context()
with socket.create_connection((TARGET,3443),timeout=10) as raw:
    with context.wrap_socket(raw,server_hostname=DOMAIN) as secure:
        certificate=secure.getpeercert();fingerprint=hashlib.sha256(secure.getpeercert(binary_form=True)).hexdigest();protocol=secure.version()
check('正式证书链、域名和有效期通过严格TLS验证',('DNS',DOMAIN) in certificate['subjectAltName'])
try:
    with socket.create_connection((TARGET,3443),timeout=10) as raw:context.wrap_socket(raw,server_hostname='wrong.invalid')
except ssl.SSLCertVerificationError:rejected=True
else:rejected=False
check('错误域名证书被拒绝，无跳过校验',rejected)
check('HTTPS工作台与前端脚本可用',call(None,'GET','/workbench')[0]==200 and call(None,'GET','/workbench.js')[0]==200)
check('HTTPS匿名业务接口仍受保护',call(None,'GET','/api/v1/ops/bootstrap')[0]==401)
for role,a in accounts.items():tokens[role]=ok(None,'POST','/api/v1/login',{k:a[k] for k in ['username','password']})['token']
check('老板与员工通过HTTPS登录且角色正确',boot('boss')['me']['boss'] and not boot('employee')['me']['boss'])
check('HTTPS员工不能派单',call('employee','POST','/api/v1/ops/tasks',{'title':'越权'})[0]==403)
shops=[s['id'] for s in boot('boss')['shops']]
key=str(uuid.uuid4());payload={'title':'【HTTPS联调】ABC证书接入验收','instructions':'只验证模拟业务和HTTPS，不操作真实店铺。','employee_id':2,'shop_ids':shops,'urgent':True}
a=ok('boss','POST','/api/v1/ops/tasks',payload,key);b=ok('boss','POST','/api/v1/ops/tasks',payload,key);tid=a['id']
check('HTTPS派单重传保持幂等',a==b)
n=next(n for n in boot('employee')['notifications'] if n['task_id']==tid and n['kind']=='dispatch');post('employee','/notifications/'+n['id']+'/ack',{})
check('HTTPS收到确认单独保存',any(x['id']==n['id'] and x['confirmed_at'] is not None for x in boot('employee')['notifications']))
post('employee','/tasks/'+tid+'/problem',{'kind':'approval','summary':'【HTTPS联调】模拟核价','detail':{'product_name':'模拟商品','sku':'HTTPS-DEMO','employee_advice':'只做流程测试','costs':{'sale_price':'19.80','purchase_cost':'12.00','platform_fee':None,'fulfillment_cost':None,'advertising_cost':None}}})
r=next(r for r in boot('boss')['requests'] if r['task_id']==tid and r['status']=='pending')
check('HTTPS审批详情门槛仍在服务端执行',call('boss','POST','/api/v1/ops/requests/'+r['id']+'/reply',{'decision':'approve','note':'未查看'})[0]==403)
full=ok('boss','GET','/api/v1/ops/requests/'+r['id']);post('boss','/requests/'+r['id']+'/reply',{'decision':'approve','note':'【HTTPS联调】模拟审批通过','view_token':full['view_token']})
reply=next(n for n in boot('employee')['notifications'] if n['request_id']==r['id'] and n['kind']=='reply');post('employee','/notifications/'+reply['id']+'/ack',{})
check('HTTPS老板审批、回复和员工确认走通',next(t for t in boot('employee')['tasks'] if t['id']==tid)['status']=='active')
post('employee','/tasks/'+tid+'/complete',{})
check('HTTPS员工完成仍需老板验收',next(t for t in boot('employee')['tasks'] if t['id']==tid)['status']=='submitted')
r=next(r for r in boot('boss')['requests'] if r['task_id']==tid and r['kind']=='completion');post('boss','/requests/'+r['id']+'/reply',{'decision':'approve','note':'【HTTPS联调】验收完成'})
task=wait(lambda:next((t for t in boot('boss')['tasks'] if t['id']==tid and t['engine_id']),None))
wait(lambda:ok('boss','GET','/api/v1/tasks/'+str(task['engine_id']))['done'])
check('HTTPS最终验收同步官方任务引擎',True)
master=subprocess.check_output(['systemctl','--user','show','douyin-pilot-https','--property=MainPID','--value'],text=True).strip()
subprocess.run(['/usr/bin/python3',str(ROOT/'deploy/install_tls.py')],check=True)
check('证书安全加载后服务主进程保持运行',master==subprocess.check_output(['systemctl','--user','show','douyin-pilot-https','--property=MainPID','--value'],text=True).strip() and call(None,'GET','/workbench')[0]==200)
ports=subprocess.check_output(['ss','-ltnH'],text=True)
addresses=[r.split()[3] for r in ports.splitlines()]
expected={'127.0.0.1:3443','192.168.1.10:3443'} if LAN else {'127.0.0.1:3443'}
check('监听范围符合批准配置，未开放其他3443地址或80/443', {a for a in addresses if a.rsplit(':',1)[-1]=='3443'}==expected and not any(a.rsplit(':',1)[-1] in ('80','443') for a in addresses))
check('原3456和网关3460仍仅监听回环', {a for a in addresses if a.rsplit(':',1)[-1] in ('3456','3460')}=={'127.0.0.1:3456','127.0.0.1:3460'})
result={'checks':checks,'domain':DOMAIN,'protocol':protocol,'leaf_sha256':fingerprint,'certificate_not_after':certificate['notAfter'],'strict_certificate_validation':True,'scope':TARGET+':3443 from this Ubuntu only; external/mobile acceptance pending'}
folder=ROOT/('evidence/lan-https' if LAN else 'evidence/https');folder.mkdir(parents=True,exist_ok=True)
(folder/'results.json').write_text(json.dumps(result,ensure_ascii=False,indent=2));print(str(len(checks))+' HTTPS checks passed')
