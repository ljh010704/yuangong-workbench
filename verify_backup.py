#!/usr/bin/env python3
"""Extract a pilot backup into a new directory and validate it without restoring any live service."""
import argparse
import json
from pathlib import Path
import sqlite3
import tarfile
import time

ROOT=Path(__file__).resolve().parent
parser=argparse.ArgumentParser();parser.add_argument('archive',type=Path);args=parser.parse_args()
target=ROOT/'backups'/('verify-'+str(time.time_ns()));target.mkdir(mode=0o700,parents=True)
with tarfile.open(args.archive)as archive:archive.extractall(target,filter='data')
manifest=json.loads((target/'runtime/backup-manifest.json').read_text())
assert manifest['scope']=='isolated pilot only'
for relative in ['runtime/operations.db','runtime/engine/engine.db','runtime/legacy-permissions.db']:
    path=target/relative
    with sqlite3.connect('file:'+str(path)+'?mode=ro',uri=True)as db:
        assert db.execute('PRAGMA integrity_check').fetchone()[0]=='ok',relative
        if relative=='runtime/operations.db':
            for table,count in manifest['tables'].items():
                assert db.execute('SELECT COUNT(*) FROM '+table).fetchone()[0]==count,table
print(json.dumps({'pass':True,'scope':'isolated copy only','restored_to':str(target),'verified_tables':manifest['tables']},ensure_ascii=False,indent=2))
