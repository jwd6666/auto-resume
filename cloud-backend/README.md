# AutoResume 云端管控后端

AutoResume 桌面套件的云端服务：账号认证与封禁、云端托管模型（客户无需自备 API Key）、每日 Token 额度管控、客户端版本更新推送。

技术栈：FastAPI + SQLAlchemy（默认 SQLite，可切 PostgreSQL），管理后台为零构建的静态单页 `static/admin.html`。

## 架构

```
Electron 客户端
  └─ 本地 sidecar (backend/)
       ├─ /auth/login + /auth/heartbeat（启动验证 + 60s 心跳，封禁即时生效）
       ├─ /client/models          拉取已发布模型模板（一键导入）
       ├─ /client/models/chat[/stream]  云端代理对话请求（配额计费）
       ├─ /client/latest-release  检查版本更新
       └─ 浏览器访问 /admin       管理后台
```

## 部署

```bash
cd cloud-backend
pip install -r requirements.txt
cp .env.example .env        # 修改 JWT_SECRET（必须，否则拒绝启动）
python scripts/create_admin.py <管理员账号> <密码>
python run.py               # 默认 0.0.0.0:8000
```

`.env` 关键项：`JWT_SECRET`（随机长串）、`DATABASE_URL`、`DAILY_TOKEN_QUOTA`（每用户每日 token 额度兜底默认值）、`SMTP_USER` / `SMTP_PASSWORD`（QQ 邮箱发信账号与 SMTP 授权码，自助注册发验证码必需；不配置则注册页提示无法发码，人工开通不受影响）。

生产建议：Nginx 反代 + HTTPS + PostgreSQL；`cloud.db`、`.env` 含密钥与用户数据，勿入版本库。

## 管理后台

浏览器访问 `http://<server>:8000/admin`，管理员登录后六个页面：

| 页面 | 能力 |
|------|------|
| 仪表盘 | 用户/用量总览、最近活跃用户 |
| 用户管理 | 创建用户（默认密码 123456）、封禁/解封、重置密码、删除、**调整奖励池**；列表展示奖励池余额 / 邀请人数 / 自助注册标记 |
| 版本管理 | 草稿 → 发布 → 撤回；版本号 + 更新说明 + 下载外链 + 强制更新 |
| 模型管理 | 模型模板 CRUD：Base URL / API Key / 上下文 / 工具轮次，发布后客户端可拉取 |
| 用量统计 | 今日/累计 token 与请求数、按日按用户明细（含奖励池消耗）、**额度调整（见下）** |
| 增长配置 | 自助注册开关、注册赠送 / 新用户日额度 / 签到与连签加成 / 邀请双向奖励与每日计奖上限，SMTP 配置状态 |

## Token 额度体系

每日额度按**北京时间**日期重置，生效优先级：**个人额度 > 整体默认额度 > 环境变量 `DAILY_TOKEN_QUOTA`**。

- 记账方式「预留 + 结转」：请求准入前按 `输入估算 + max_tokens` 原子预留（并发不超卖），结束后按服务商 `usage.total_tokens` 结转为实际用量；上游报错全额退还
- **两层额度**：先扣每日基础额度（每天重置），不足时整笔改扣**奖励池**（`users.bonus_tokens`，永久余额，来自注册赠送 / 每日签到 / 邀请奖励 / 管理员调整），两边都不足返回 429
- 用量统计页可「提升整体额度」（写入 `system_settings` 表，重启不丢）或按行「提升/调整额度」（写 `users.daily_token_quota`，输 0 恢复跟随整体默认）
- 调整**当日即时生效**，无需等到次日重置；超额请求返回 429 并提示实际生效额度

## 自助注册与增长体系

- **注册**：仅 `@qq.com` 邮箱（foxmail 别名不放行）；验证码 6 位数字、5 分钟有效、错 5 次作废，60s 重发冷却，单邮箱每日 10 条 / 单 IP 每日 20 条限频；注册成功即登录并绑定当前电脑
- **注册赠送**：默认送 100,000 奖励池 tokens，个人日基础额度默认 50,000（增长配置页可改）；管理员开通的老账号不受影响
- **每日签到**：北京时间一天一次，默认 +20,000；连签满 7 天当天额外 +50,000（周期与数额可配）
- **邀请**：每人一个 8 位邀请码（老账号首次访问邀请页自动补生成）；注册填码双向计奖（默认邀请人 +100,000 / 被邀人 +50,000）；不能自邀、同一设备指纹只计奖一次、每人每日计奖上限 10 个、封禁账号的邀请码不计奖
- 所有奖励进永久奖励池；数值在管理后台「增长配置」改，即时生效

## 封禁生效机制

1. sidecar 每 60s 心跳，云端封禁后心跳返回 403 → sidecar 进入 `banned` 状态
2. sidecar 中间件拦截所有业务请求（HTTP 403 / WebSocket 1008 拒绝）
3. 前端每 5s 轮询 `/api/auth/status`，检测到 `banned` 立即切到封禁提示页
4. 断网宽限期 24h：云端不可达时本地可继续使用，超时后要求重新联网验证（`backend/app/core/cloud_auth.py` 的 `HEARTBEAT_GRACE_HOURS`）

## 版本更新推送机制

1. sidecar 登录后每小时拉一次 `/client/latest-release`（`backend/app/core/updates.py`）
2. 与本地版本号（Electron 注入 `AUTORESUME_APP_VERSION`，来自 package.json）语义化对比，仅更高版本提示
3. 前端每 60s 轮询本地 `/api/updates/check`，`should_prompt=true` 时顶部显示更新横幅
4. 横幅「立即更新」为**站内更新**：桌面端从云端下载安装包到临时目录（带进度）→ 静默安装（`/S --updated`）→ 自动重启到新版本；没上传安装包的版本退回「前往下载」用系统浏览器打开外链；「跳过此版本」持久化不再提醒；「设置 → 系统设置」可整体关闭更新提示
5. **强制更新**（后台勾选）：横幅红色不可关闭、不受用户设置影响

发布流程：`改根 package.json 的 version → npm run dist:win → 管理后台「版本管理」填版本号 + 选择 release/BOSS自动招呼助手-Setup-x.x.x.exe → 保存草稿 → 发布`。
安装包保存在 `cloud-backend/uploads/releases/<版本号>.exe`（`RELEASE_FILES_DIR` 可改），客户端通过公开地址 `/releases/download/{id}` 下载（无需登录）。
部署注意：安装包约 350-400 MB，Nginx 反代需在对应 server 块加 `client_max_body_size 600m;`，否则后台上传会被 413 拒绝；若客户端拿到的 `in_app_url` 域名/协议不对，在 `.env` 设置 `PUBLIC_BASE_URL=https://你的域名`。

## 客户端接入云端

- 开发期：sidecar 默认连 `http://127.0.0.1:8000`（`backend/app/core/config.py` 的 `CLOUD_SERVER_URL`）
- 打包期：构建机设置环境变量后打包，`scripts/write-cloud-url.cjs` 会将其写入 `electron/cloud-config.json` 注入客户端：

```powershell
$env:AUTORESUME_CLOUD_URL="https://cloud.yourdomain.com"
npm run dist:win
```

## API 一览

**认证（用户侧）**

| 方法 | 路径 | 说明 |
|------|------|------|
| POST | `/auth/send-code` | 发送注册验证码（仅 QQ 邮箱，限频） |
| POST | `/auth/register` | 自助注册（验证码 + 密码 + 选填邀请码），成功即返回 JWT 并绑定设备 |
| POST | `/auth/login` | 登录，返回 JWT（首次登录绑定电脑，需带 `X-Device-Id` / `X-Device-Name`） |
| POST | `/auth/logout` | 注销当前会话（清空 `session_id`，token 立即失效） |
| GET | `/auth/me` | 当前用户信息 |
| POST | `/auth/heartbeat` | 心跳（封禁/过期/被顶号返回 401/403） |
| POST | `/auth/change-password` | 修改密码 |
| GET / POST | `/auth/checkin` | 签到状态 / 每日签到（需登录） |
| GET | `/auth/invite` | 我的邀请码与邀请战绩（需登录） |
| GET | `/auth/usage` | 额度用量（含奖励池余额与当日池消耗，需登录） |

> 单设备 / 单会话：普通用户首次登录即绑定设备指纹（`users.device_id`），其他电脑登录返回 403；
> 每次登录刷新 `users.session_id` 并写入 JWT 的 `sid`，旧 token 立即失效。换机或用户重装系统后，
> 在管理后台「解绑设备」即可让其在任意电脑重新登录。

**客户端（需登录）**

| 方法 | 路径 | 说明 |
|------|------|------|
| GET | `/client/models` | 已发布模型模板列表（不含 API Key） |
| POST | `/client/models/chat` | 云端代理非流式对话（配额计费） |
| POST | `/client/models/chat/stream` | 云端代理 SSE 流式对话（配额计费） |
| GET | `/client/latest-release` | 最新已发布版本，无则返回 null |

**管理后台（需管理员，`/admin/*` 统一鉴权）**

| 方法 | 路径 | 说明 |
|------|------|------|
| GET | `/admin/users` | 用户列表（搜索/过滤/分页） |
| POST | `/admin/users` | 创建用户（固定 role=user） |
| PUT | `/admin/users/{id}` | 改昵称 / 重置密码 |
| POST | `/admin/users/{id}/ban` / `unban` | 封禁（带原因）/ 解封 |
| POST | `/admin/users/{id}/unbind-device` | 解绑设备（清空绑定 + 作废当前会话） |
| DELETE | `/admin/users/{id}` | 删除用户 |
| PUT | `/admin/users/{id}/quota` | 个人日额度（null=恢复跟随整体） |
| PUT | `/admin/users/{id}/bonus` | 调整奖励池余额（delta 正负均可，结果不低于 0） |
| GET / PUT | `/admin/quota` | 整体默认日额度（PUT null=恢复环境变量默认） |
| GET / PUT | `/admin/growth` | 增长配置：注册开关 / 赠送与奖励数值（含 SMTP 配置状态） |
| GET | `/admin/stats` | 用户与用量总览 |
| GET | `/admin/usage` | 按日按用户用量明细（含生效额度） |
| GET / POST | `/admin/models` | 模型模板列表 / 新建 |
| PUT / DELETE | `/admin/models/{id}` | 编辑 / 删除 |
| POST | `/admin/models/{id}/publish` | 发布 / 撤回 |
| GET / POST | `/admin/releases` | 版本列表 / 新建（草稿） |
| POST | `/admin/releases/upload` | 创建版本并上传安装包（multipart：version/notes/download_url/force/file） |
| POST / DELETE | `/admin/releases/{id}/file` | 给已有版本上传/替换安装包 / 删除安装包 |
| GET / HEAD | `/releases/download/{id}` | 公开下载安装包（无需登录）；无安装包时 302 跳转外链 |
| PUT / DELETE | `/admin/releases/{id}` | 编辑 / 删除 |
| POST | `/admin/releases/{id}/publish` | 发布 / 撤回 |

数据库结构变更由 `init_db` 启动时自动轻量迁移（SQLite 加列），无需手工操作。
