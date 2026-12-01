#!/usr/bin/env python3
"""Validate the incoming certificate, publish a matched pair, and reload only the local test proxy."""
from datetime import datetime, timezone
import fcntl
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import uuid

ROOT=Path(__file__).resolve().parents[1]
TLS=ROOT/'runtime/tls'
NGINX=ROOT/'runtime/nginx-dist/usr/sbin/nginx'
DOMAIN='your-domain.duckdns.org'
UNIT='douyin-pilot-https'
os.umask(0o077)

def command(args):
    result=subprocess.run(args,capture_output=True,timeout=20)
    if result.returncode:raise RuntimeError('validation command failed: '+args[0])
    return result.stdout

def record(status):
    path=TLS/'install-status.json'
    previous=json.loads(path.read_text()) if path.exists() else {}
    for key in ('last_success_at','last_failure_at'):
        if key in previous:status[key]=previous[key]
    status['last_failure_at' if status['status'].startswith('failed') else 'last_success_at']=status['checked_at']
    temp=TLS/'install-status.tmp';temp.write_text(json.dumps(status,indent=2));os.replace(temp,path)
    with (TLS/'install-history.jsonl').open('a') as history:history.write(json.dumps(status)+'\n')

def main():
    TLS.mkdir(mode=0o700,parents=True,exist_ok=True)
    with (TLS/'install.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        old=os.readlink(TLS/'current') if (TLS/'current').is_symlink() else None
        published=False
        try:
            chain=TLS/'incoming/fullchain.pem';key=TLS/'incoming/key.pem'
            public=command(['openssl','x509','-in',str(chain),'-pubkey','-noout'])
            if public!=command(['openssl','pkey','-in',str(key),'-pubout']):raise RuntimeError('certificate/key mismatch')
            command(['openssl','x509','-in',str(chain),'-noout','-checkend','86400'])
            command(['openssl','verify','-purpose','sslserver','-verify_hostname',DOMAIN,'-CApath','/etc/ssl/certs','-untrusted',str(chain),str(chain)])
            name='revisions/'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')+'-'+uuid.uuid4().hex[:8]
            revision=TLS/name;revision.mkdir(mode=0o700,parents=True)
            for source in (chain,key):
                target=revision/source.name;shutil.copyfile(source,target);target.chmod(0o600)
            temp=TLS/('current-'+uuid.uuid4().hex);temp.symlink_to(name);os.replace(temp,TLS/'current');published=True
            command([str(NGINX),'-p',str(ROOT)+'/', '-c',str(ROOT/'deploy/nginx-local.conf'),'-e','stderr','-t'])
            env={**os.environ,'XDG_RUNTIME_DIR':'/run/user/'+str(os.getuid()),'DBUS_SESSION_BUS_ADDRESS':'unix:path=/run/user/'+str(os.getuid())+'/bus'}
            active=subprocess.run(['systemctl','--user','is-active','--quiet',UNIT],env=env).returncode==0
            if active:
                result=subprocess.run(['systemctl','--user','reload',UNIT],env=env,capture_output=True,timeout=20)
                if result.returncode:raise RuntimeError('local proxy reload failed')
            status={'status':'reloaded' if active else 'installed_proxy_not_running','checked_at':datetime.now(timezone.utc).isoformat(),'domain':DOMAIN,'revision':name,'certificate_sha256':hashlib.sha256(chain.read_bytes()).hexdigest()}
        except Exception as error:
            if published:
                if old:
                    temp=TLS/('rollback-'+uuid.uuid4().hex);temp.symlink_to(old);os.replace(temp,TLS/'current')
                else:(TLS/'current').unlink(missing_ok=True)
            status={'status':'failed_previous_certificate_kept','checked_at':datetime.now(timezone.utc).isoformat(),'error':str(error)}
            record(status)
            print('TLS installation failed; previous certificate retained',flush=True)
            return 1
        record(status)
        print('TLS certificate validated; '+status['status'],flush=True)
        return 0

if __name__=='__main__':raise SystemExit(main())
