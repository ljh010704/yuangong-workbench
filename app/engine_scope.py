"""Rotate the dedicated token only during an authenticated supervisor request."""
import json
import os
import tempfile
import uuid
from datetime import datetime,timedelta,timezone
from pathlib import Path

SCOPES={'tasks':['read_all','read_one','create','update'],'tasks_assignees':['create','read_all','delete']}

def ensure(ops,user,boss,headers):
 ops.require(boss,'只有老板可以更新引擎同步权限',403)
 path=Path(ops.base.config['engine_auth_file'])
 ops.require(path.is_file() and not path.is_symlink(),'引擎令牌文件不可用',503)
 old=json.loads(path.read_text())
 try:valid_until=datetime.fromisoformat(old.get('expires_at','').replace('Z','+00:00'))
 except (AttributeError,ValueError,TypeError):valid_until=datetime.min.replace(tzinfo=timezone.utc)
 if valid_until.tzinfo is None:valid_until=valid_until.replace(tzinfo=timezone.utc)
 if old.get('assignee_delete') is True and valid_until>datetime.now(timezone.utc)+timedelta(days=7):return {'message':'负责人交接权限已就绪'}
 expiry=(datetime.now(timezone.utc)+timedelta(days=30)).isoformat();created=None;replaced=False
 try:
  created=ops.base.request_json(headers,'PUT','/tokens',{'title':'工作台任务同步（含负责人交接）','expires_at':expiry,'permissions':SCOPES})
  candidate={'kind':'api_token','token':created['token'],'token_id':created['id'],'expires_at':expiry,'assignee_delete':True}
  ops.base.request_json({'Authorization':'Bearer '+candidate['token']},'GET','/tasks?per_page=1')
  backup=path.parent/('engine-auth-before-handoff-'+uuid.uuid4().hex+'.json')
  fd=os.open(backup,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
  with os.fdopen(fd,'wb') as out:out.write(path.read_bytes());out.flush();os.fsync(out.fileno())
  fd,temp=tempfile.mkstemp(prefix='.engine-auth-',dir=path.parent)
  try:
   os.fchmod(fd,0o600)
   with os.fdopen(fd,'w') as out:json.dump(candidate,out);out.flush();os.fsync(out.fileno())
   os.replace(temp,path);replaced=True
  finally:
   if os.path.exists(temp):os.unlink(temp)
  return {'message':'负责人交接权限已更新，原令牌已备份'}
 finally:
  if created is not None and not replaced:ops.base.upstream('DELETE','/api/v1/tokens/'+str(created['id']),headers)
