# 三店运营工作台

三家抖音小店的内部运营系统：任务派单与验收、选品库、售后案件、经营数据、员工休假代班、通知推送。

单机自建，零第三方依赖：后端只用 Python 3 标准库，数据存 SQLite 单文件，前端 React。

## 架构

```
员工手机 / 老板电脑 / 爱上货采集端
        ↓
公网入口：动态域名 + 路由器端口转发
        ↓
nginx（TLS 终结、限流）
        ↓
网关 douyin-pilot（Python 标准库，:3460）
   ├─ 鉴权、登录限流、静态资源、API 反向代理
   └─ 业务模块（同一进程内）
        ├─ operations.py     任务派单、状态机、排期、验收
        ├─ selection.py      选品库、批次领取、店铺确认、上架回填
        ├─ business.py       售后案件、店铺、经营记录、订单导入
        ├─ daily_work.py     日常任务与时间表
        ├─ staff_leave.py    休假额度、休班预约、代班
        ├─ order_import.py   订单报表解析与批次撤销
        ├─ quality.py        质检记录
        ├─ notification_provider.py  站内通知与推送
        ├─ accounts.py / login_guard.py  账号、权限、登录防护
        └─ enrich.py         抖音短链解析（标题/价格/销量）
        ↓
SQLite operations.db（WAL，写入走全局锁串行）
```

旁路组件：

- `douyin-collector-proxy-public`：mitmproxy 拦截爱上货 App 的上货请求，把商品数据写入选品库
- `douyin-pilot-backend`：Vikunja 任务引擎，通过私有 Unix socket 通信

## 目录

| 路径 | 内容 |
|---|---|
| `app/` | 后端全部源码；`workbench.*` / `theme-jinx.css` 为原版前端（已冻结，仅作兜底，入口 `/v1`） |
| `workbench-react/` | React 18 + Vite 5 + Tailwind 3.4 前端（主入口 `/workbench`） |
| `tests/` | 后端单元测试（标准库 unittest） |
| `deploy/` | nginx、dnsmasq、systemd 服务与定时器模板（域名与路径已脱敏） |
| `*.py` | 运维脚本：初始化、备份校验、通知配置、品牌规则导入等 |

## 本地运行

要求 Python 3.11+，无第三方包。

```bash
python3 setup_pilot.py          # 初始化运行目录与配置（会生成随机账号密码）
python3 app/gateway.py --config runtime/app.json
```

默认监听 `127.0.0.1:3460`。首次启动日志里会打印初始账号。

## 前端构建

要求 Node 20。

```bash
cd workbench-react
npm install
npm run build
rm -f ../app/dist-v2/assets/* && cp -r dist/* ../app/dist-v2/
```

必须**先清空 `dist-v2/assets` 再复制**，否则历史构建产物会无限堆积。构建后检查退出码，不要用 `| tail` 吞掉失败。

## 测试

```bash
python3 tests/test_operations.py
python3 tests/test_notifications.py
```

## 部署

`deploy/` 内是 systemd 用户级服务与 nginx 模板，按需替换域名、证书路径和用户后启用：

- `douyin-pilot.service`：网关（改动 Python 后必须重启；静态资源每次从磁盘读）
- `douyin-pilot-backend.service`：Vikunja 引擎
- `douyin-pilot-https.service`：本地 HTTPS 代理
- `douyin-pilot-backup.timer`：每夜全量备份

网关、引擎、采集代理均为**用户级服务**，查询与重启用 `systemctl --user`。

出网故障排查顺序：ping 网关 → ping 公网 IP → `getent hosts 域名` → IP 直连 HTTPS。DNS 配置错误会导致邮件、推送、选品补全全部失效。

## 数据说明

**本仓库不含任何业务数据。** 运行数据位于部署机器的 `runtime/`（SQLite 数据库、配置、TLS 私钥），备份位于 `backups/`，均被 `.gitignore` 排除。迁移时单独拷贝这两个目录。

## 关键业务约定

- 「确认收到」不等于「完成」，所有任务以老板验收为准
- 领取和复制链接不代表已上架；上架需人工登记并在平台核实
- 限售品牌商品默认不进待领取池，需录入人或老板确认后放行
- 缺失数据留空，不允许填 0 冒充「零」
- 紧急任务在工作时段内立即插队；下班后提交的顺延到下一工作时段，不在深夜推送
