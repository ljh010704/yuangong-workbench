#!/usr/bin/env python3
"""把品牌限售变更表（xlsx）导入工作台，作为选品提交的过滤规则。
用法：python3 import_brand_restrictions.py [xlsx路径]
默认路径为桌面上的《品牌限售变更表.xlsx》。重复运行会整体刷新，不会重复累积。
依赖本机 editor_sdk 服务（默认自动探测 39099-39108 端口）。"""
import csv, io, json, sqlite3, subprocess, sys
from pathlib import Path

ROOT=Path(__file__).resolve().parent
XLSX=sys.argv[1] if len(sys.argv)>1 else str(Path.home()/'桌面'/'品牌限售变更表.xlsx')
EDSDK='/opt/WorkBuddy/resources/app.asar.unpacked/resources/plugins/workbuddy-builtin/skills/tencent-local-office-edit/edsdk.py'

r=subprocess.run(['python3',EDSDK,'call','open_file','file_path='+XLSX],capture_output=True,text=True)
if 'file_id=' not in r.stdout:
    print('打开限售表失败：',r.stdout.strip()[-160:] or r.stderr.strip()[-160:]);sys.exit(1)
fid=r.stdout.strip().split('file_id=')[-1]  # open_file 输出不是 JSON，file_id 在末尾
raw=subprocess.run(['python3',EDSDK,'call','sheet_get_sheet_info','file_id='+fid],capture_output=True,text=True).stdout
sheets=json.loads(raw[raw.index('{'):])['sheets']
sheet_id=sheets[0]['sheet_id'];total=sheets[0]['used_row_count']

rows=[]
for start in range(0,total,2000):
    end=min(start+1999,total-1)
    out=subprocess.run(['python3',EDSDK,'call','sheet_get_cell_data','--json',
        json.dumps({'file_id':fid,'sheet_id':sheet_id,'start_row':start,'start_col':0,'end_row':end,'end_col':2,'return_csv':True})],
        capture_output=True,text=True).stdout
    obj=json.loads(out[out.index('{'):])
    rows.extend(list(csv.reader(io.StringIO(obj['csv_data']))))
data=rows[1:]
brands={}
for row in data:
    if len(row)>=3 and row[0].strip():brands.setdefault(row[0].strip().lower(),(row[0].strip(),row[1].strip(),row[2].strip()))
db=sqlite3.connect(ROOT/'runtime/operations.db')
db.execute('CREATE TABLE IF NOT EXISTS brand_restrictions(brand TEXT PRIMARY KEY,kind TEXT,change TEXT)')
db.execute('DELETE FROM brand_restrictions')
db.executemany('INSERT INTO brand_restrictions VALUES(?,?,?)',brands.values())
db.commit();n=db.execute('SELECT count(*) FROM brand_restrictions').fetchone()[0];db.close()
print(f'已刷新品牌限售规则：{n} 个品牌（来自 {len(data)} 行）。选品提交时自动过滤，命中即跳过并记录。')
