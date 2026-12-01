#!/usr/bin/env python3
"""Back up only the isolated pilot. This never stops or reads the production Vikunja service."""
from datetime import datetime
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import tarfile

ROOT=Path(__file__).resolve().parent
UNITS=['douyin-pilot-https','douyin-pilot','douyin-pilot-backend']
os.umask(0o077)
backup_dir=ROOT/'backups';backup_dir.mkdir(mode=0o700,exist_ok=True)
active={unit:subprocess.run(['systemctl','--user','is-active','--quiet',unit]).returncode==0 for unit in UNITS}
running=[unit for unit in UNITS if active[unit]]
if running:subprocess.run(['systemctl','--user','stop',*running],check=True)
try:
    manifest={'created':datetime.now().astimezone().isoformat(),'scope':'isolated pilot only','production_modified':False,'tables':{}}
    with sqlite3.connect('file:'+str(ROOT/'runtime/operations.db')+'?mode=ro',uri=True) as db:
        assert db.execute('PRAGMA integrity_check').fetchone()[0]=='ok'
        for table in ['tasks','requests','events','notifications','idempotency','engine_outbox','notification_channel_meta','notification_delivery','notification_attempts','notification_account_blocks']:
            if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",(table,)).fetchone() is None:continue
            manifest['tables'][table]=db.execute('SELECT COUNT(*) FROM '+table).fetchone()[0]
    (ROOT/'runtime/backup-manifest.json').write_text(json.dumps(manifest,ensure_ascii=False,indent=2))
    dest=backup_dir/(datetime.now().strftime('pilot-%Y%m%d-%H%M%S')+'.tar.gz')
    def include(info):
        parts=Path(info.name).parts
        return None if '__pycache__' in parts or 'restore-check' in parts else info
    with tarfile.open(dest,'x:gz')as archive:
        archive.add(ROOT/'runtime',arcname='runtime',filter=include)
        archive.add(ROOT/'app',arcname='app',filter=include)
        for name in ['setup_pilot.py','backup_pilot.py','verify_backup.py','README.md','implementation_plan.md','configure_notifications.py','deploy','docs','第一版验收报告.md']:
            path=ROOT/name
            if path.exists():archive.add(path,arcname=name)
    print(dest)
finally:
    for unit in reversed(UNITS):
        if active[unit]:subprocess.run(['systemctl','--user','start',unit],check=True)
