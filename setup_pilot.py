#!/usr/bin/env python3
"""Create an isolated pilot; never opens or modifies the existing Vikunja database."""
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
import time
from zoneinfo import ZoneInfo

root=Path(__file__).resolve().parent;runtime=root/'runtime';runtime.mkdir(exist_ok=True,mode=0o700)
engine=runtime/'engine';engine.mkdir(exist_ok=True,mode=0o700);(engine/'files').mkdir(exist_ok=True,mode=0o700)
binary=root.parent/'vikunja/bin/vikunja'
config_file=engine/'config.json'
if not config_file.exists():
 cfg={'service':{'unixsocket':'/run/user/1000/douyin-pilot.sock','unixsocketmode':'0o600','publicurl':'http://localhost:3460/','rootpath':str(engine),'secret':secrets.token_hex(48),'timezone':'Asia/Shanghai','enableregistration':False},'database':{'type':'sqlite','path':str(engine/'engine.db')},'files':{'basepath':str(engine/'files')},'mailer':{'enabled':False},'log':{'level':'WARN'}}
 config_file.write_text(json.dumps(cfg,ensure_ascii=False,indent=2));config_file.chmod(0o600)
 accounts={name:{'username':username,'password':secrets.token_urlsafe(16),'email':username+'@example.invalid'} for name,username in [('boss','pilot_boss'),('employee','pilot_employee')]}
 for account in accounts.values():
  result=subprocess.run([str(binary),'user','create','--config',str(config_file),'-u',account['username'],'-p',account['password'],'-e',account['email']],capture_output=True,text=True)
  if result.returncode:raise RuntimeError('模拟账号创建失败：'+result.stderr)
 p=runtime/'accounts.json';p.write_text(json.dumps(accounts,indent=2));p.chmod(0o600)
else:accounts=json.loads((runtime/'accounts.json').read_text())
units=Path.home()/'.config/systemd/user'
backend=f'''[Unit]
Description=Isolated Douyin pilot Vikunja engine

[Service]
ExecStart="{binary}" --config "{config_file}"
WorkingDirectory={engine}
Restart=on-failure
RestartSec=2
UMask=0077
NoNewPrivileges=true
PrivateTmp=true
'''
(units/'douyin-pilot-backend.service').write_text(backend)
subprocess.run(['systemctl','--user','daemon-reload'],check=True);subprocess.run(['systemctl','--user','start','douyin-pilot-backend'],check=True)
for _ in range(100):
 if Path('/run/user/1000/douyin-pilot.sock').exists():break
 time.sleep(.1)
sys.path.insert(0,str(root/'app'));from gateway import Policy
appconfig=runtime/'app.json'
if appconfig.exists():cfg=json.loads(appconfig.read_text())
else:cfg={'host':'127.0.0.1','port':3460,'upstream_socket':'/run/user/1000/douyin-pilot.sock','workflow_db':str(runtime/'legacy-permissions.db'),'operations_db':str(runtime/'operations.db'),'supervisor_ids':[1],'employees':[{'id':2,'username':'pilot_employee','name':'运营员工 01'}],'engine_auth_file':str(runtime/'engine-auth.json'),'engine_project_id':0,'data_source':'隔离验收环境 · 模拟业务数据（不是实时订单）','demo_clock':{'business_epoch':datetime(2026,10,28,10,tzinfo=ZoneInfo('Asia/Shanghai')).timestamp(),'wall_epoch':time.time()}}
policy=Policy(cfg)
login=policy.request_json({},'POST','/login',{**{k:accounts['boss'][k] for k in ['username','password']},'long_token':True})
headers={'Authorization':'Bearer '+login['token']}
if not cfg['engine_project_id']:
 p=policy.request_json(headers,'PUT','/projects',{'title':'ABC三店｜隔离试点任务引擎','description':'仅使用公开API。工作台样例，不是真实订单。'})
 cfg['engine_project_id']=p['id']
 policy.request_json(headers,'PUT',f'/projects/{p["id"]}/users',{'username':accounts['employee']['username'],'permission':1})
auth_file=runtime/'engine-auth.json'
auth=json.loads(auth_file.read_text()) if auth_file.exists() else {}
if auth.get('kind')!='api_token':
 expires=(datetime.now(timezone.utc)+timedelta(days=30)).isoformat()
 credential=policy.request_json(headers,'PUT','/tokens',{'title':'隔离工作台任务同步专用','expires_at':expires,'permissions':{'tasks':['read_all','read_one','create','update'],'tasks_assignees':['create','read_all']}})
 auth={'kind':'api_token','token':credential['token'],'token_id':credential['id'],'expires_at':expires}
for filename,value in [('app.json',cfg),('engine-auth.json',auth)]:
 p=runtime/filename;p.write_text(json.dumps(value,ensure_ascii=False,indent=2));p.chmod(0o600)
app=f'''[Unit]
Description=Douyin operations P0 pilot workbench
Requires=douyin-pilot-backend.service
After=douyin-pilot-backend.service

[Service]
WorkingDirectory={root}
ExecStart=/usr/bin/python3 "{root}/app/gateway.py" --config "{appconfig}"
Restart=on-failure
RestartSec=2
UMask=0077
NoNewPrivileges=true
PrivateTmp=true
'''
(units/'douyin-pilot.service').write_text(app)
subprocess.run(['systemctl','--user','daemon-reload'],check=True);subprocess.run(['systemctl','--user','restart','douyin-pilot'],check=True)
text='独立模拟验收环境 http://localhost:3460/workbench\n原3456账号不能用于此独立实例。\n\n'+'\n\n'.join(role+'\n用户名：'+a['username']+'\n密码：'+a['password'] for role,a in accounts.items())+'\n\n仅用于本机模拟试用，不包含真实订单或正式员工账号。\n'
p=runtime/'试用账号.txt';p.write_text(text);p.chmod(0o600)
print('Isolated pilot ready: http://localhost:3460/workbench')
