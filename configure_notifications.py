#!/usr/bin/env python3
"""Local configuration only. Does not send notifications, register accounts or change network settings."""
import argparse
from datetime import datetime
import getpass
import json
import os
from pathlib import Path

ROOT=Path(__file__).resolve().parent

def save(path, value):
    temp=path.with_suffix('.tmp')
    fd=os.open(temp,os.O_CREAT|os.O_TRUNC|os.O_WRONLY,0o600)
    with os.fdopen(fd,'w') as f:
        json.dump(value,f,ensure_ascii=False,indent=2)
    os.replace(temp,path);path.chmod(0o600)

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--bind-user',type=int,help='隐藏输入该本机用户的PushPlus令牌；首次绑定不影响渠道模式，换令牌会切回模拟待重新核对')
    parser.add_argument('--status',action='store_true',help='查看当前通知配置与每个身份的绑定状态')
    args=parser.parse_args()
    app_path=ROOT/'runtime/app.json'
    app=json.loads(app_path.read_text());path=ROOT/'runtime/notifications.json'
    cfg=json.loads(path.read_text()) if path.exists() else {'provider':'pushplus_wechat','mode':'dry_run','enabled':True,'live_since':None,'workbench_url':'','targets':{}}
    known={str(uid):'boss' for uid in app['supervisor_ids']}
    known.update({str(e['id']):'employee' for e in app['employees']})
    # 托管账号（账号系统注册的员工）运行时由 load_staff 合并进名单，这里保持同一口径
    db_path=ROOT/'runtime/operations.db'
    if db_path.exists():
        import sqlite3
        db=sqlite3.connect(f'file:{db_path}?mode=ro',uri=True)
        for uid, in db.execute("SELECT id FROM managed_accounts WHERE status='active'"):
            known.setdefault(str(uid),'employee')
        db.close()
    for uid,role in known.items():cfg['targets'].setdefault(uid,{'role':role,'token':'','recipient_verified':False,'quota_verified_on':'','daily_limit':200,'minute_limit':5,'same_content_hour_limit':3})
    if args.status:
        print('渠道模式：'+cfg.get('mode','?')+' · enabled：'+str(cfg.get('enabled'))+' · 工作台地址：'+str(cfg.get('workbench_url') or '未设置'))
        for uid,role in sorted(known.items(),key=lambda x:int(x[0])):
            t=cfg['targets'].get(uid)
            if not t:print(f'  用户{uid}（{role}）：未配置 → python3 configure_notifications.py --bind-user {uid}')
            else:
                state='已绑定' if t.get('token') else '无令牌'
                print(f"  用户{uid}（{role}）：{state} · 身份核对：{'是' if t.get('recipient_verified') else '否'} · 额度核查：{t.get('quota_verified_on') or '未记录'}")
        return
    if args.bind_user is not None:
        uid=str(args.bind_user)
        if uid not in known:parser.error('用户不在当前老板/员工名单中')
        token=getpass.getpass('本人PushPlus一对一令牌（输入不可见）：').strip()
        if len(token)<16:parser.error('令牌无效；配置未保存')
        if any(key!=uid and t.get('token')==token for key,t in cfg['targets'].items()):parser.error('两个身份不能共用同一令牌')
        verified=input('本人已核对微信接收身份及实际免费额度？输入 YES 确认：').strip().casefold()=='yes'
        was_bound=bool(cfg['targets'][uid].get('token'))
        cfg['targets'][uid].update(token=token,recipient_verified=verified,quota_verified_on=datetime.now().date().isoformat() if verified else '')
        if was_bound:
            cfg['mode']='dry_run'  # Re-binding an existing identity changes the token: live stops until re-verified.
    save(path,cfg);app['notification_config_file']=str(path);save(app_path,app)
    print('本机0600配置已保存；当前模式：'+cfg['mode']+'。本次仅保存通知配置，未发送微信、未改动网络。')
    print('已配置通知文件路径的网关会自动读取令牌更改，无需因本次绑定重启。首次新增配置路径时才需重启douyin-pilot。')

if __name__=='__main__':main()
