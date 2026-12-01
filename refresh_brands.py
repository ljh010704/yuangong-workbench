#!/usr/bin/env python3
"""刷新品牌限售规则：扫描 runtime/brand-import/inbox 里的表格，导入后归档。

支持 .xlsx / .xls / .csv；按列名识别「品牌标准名称 / 限售类型 / 变更类型」，
识别不到时取前三列。重复运行整体替换，不会累积。
"""
import csv
import shutil
import sqlite3
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
INBOX = ROOT / 'runtime' / 'brand-import' / 'inbox'
DONE = ROOT / 'runtime' / 'brand-import' / 'done'
DB = ROOT / 'runtime' / 'operations.db'
BRAND_KEYS = ('品牌', 'brand')
KIND_KEYS = ('限售', '类型', 'kind', 'rule')
CHANGE_KEYS = ('变更', 'change')


def read_rows(path):
    suffix = path.suffix.lower()
    if suffix == '.csv':
        with open(path, encoding='utf-8-sig', newline='') as f:
            return [row for row in csv.reader(f)]
    from openpyxl import load_workbook
    wb = load_workbook(path, read_only=True, data_only=True)
    rows = []
    for sheet in wb.worksheets:
        for row in sheet.iter_rows(values_only=True):
            rows.append(['' if c is None else str(c) for c in row])
    wb.close()
    return rows


def pick_columns(header):
    def find(keys, default):
        for i, cell in enumerate(header):
            text = str(cell).lower()
            if any(k.lower() in text for k in keys):
                return i
        return default
    return find(BRAND_KEYS, 0), find(KIND_KEYS, 1), find(CHANGE_KEYS, 2)


def parse(path):
    rows = [[str(c).strip() if c is not None else '' for c in row] for row in read_rows(path)]
    rows = [r for r in rows if any(c for c in r)]
    if not rows:
        return []
    brand_col, kind_col, change_col = pick_columns(rows[0])
    data = rows[1:]
    seen = {}
    for row in data:
        if len(row) <= max(brand_col, kind_col):
            continue
        brand = row[brand_col].strip()
        if not brand or brand in ('品牌标准名称', '品牌'):
            continue
        kind = row[kind_col].strip() if len(row) > kind_col else ''
        change = row[change_col].strip() if len(row) > change_col else ''
        seen.setdefault(brand.lower(), (brand, kind, change))
    return list(seen.values())


def apply(brands):
    db = sqlite3.connect(DB)
    db.execute('CREATE TABLE IF NOT EXISTS brand_restrictions(brand TEXT PRIMARY KEY,kind TEXT,change TEXT)')
    db.execute('DELETE FROM brand_restrictions')
    db.executemany('INSERT OR REPLACE INTO brand_restrictions VALUES(?,?,?)', brands)
    db.commit()
    total = db.execute('SELECT count(*) FROM brand_restrictions').fetchone()[0]
    db.close()
    return total


def main():
    INBOX.mkdir(parents=True, exist_ok=True)
    DONE.mkdir(parents=True, exist_ok=True)
    files = sorted([p for p in INBOX.iterdir()
                    if p.suffix.lower() in ('.xlsx', '.xls', '.csv') and not p.name.startswith('.')],
                   key=lambda p: p.stat().st_mtime)
    if not files:
        print('没有待导入的表格。把飞书导出的 xlsx/csv 放进 runtime/brand-import/inbox/ 即可。')
        return 0
    for path in files:
        try:
            brands = parse(path)
            if not brands:
                print(f'跳过 {path.name}：没读到品牌数据')
                continue
            total = apply(brands)
            stamp = time.strftime('%Y%m%d-%H%M%S')
            shutil.move(str(path), str(DONE / f'{stamp}-{path.name}'))
            print(f'✓ {path.name} → 导入 {len(brands)} 个品牌，当前规则库共 {total} 条')
        except Exception as exc:
            print(f'✗ {path.name} 导入失败：{exc}')
    return 0


if __name__ == '__main__':
    sys.exit(main())
