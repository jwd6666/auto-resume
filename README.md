# BOSS 直聘自动招呼助手 (auto-resume)

「本地桌面客户端 + 云端管控服务」一体化项目：Electron + React + Python(FastAPI + Playwright) 桌面端，
外加 [cloud-backend](./cloud-backend/README.md) 提供账号体系、云端托管模型、Token 额度与版本更新推送：

- ✅ 多账号并行：每个账号一个独立的 Chromium `user_data_dir`，cookie/登录态互不污染
- ✅ 自定义筛选：关键词、城市、薪资、经验、学历、公司规模、黑名单关键词
- ✅ 自动打招呼：默认每 30 秒一次（含随机抖动），每天默认上限 10 次
- ✅ 已招呼幂等：SQLite 记录每日已招呼岗位，避免重复
- ✅ 实时日志：WebSocket 推送每条操作日志
- ✅ 启停可控：开始 / 暂停 / 继续 / 停止
- ✅ **简历 Agent**：AI 驱动的简历解析、生成、排版、评估与对话编辑
- ✅ **岗位匹配**：基于能力模型的岗位-简历双向匹配评估
- ✅ **AI 对话编辑**：通过自然语言对话修改简历内容，支持元素拾取定位
- ✅ **简历导出**：支持 PDF（系统浏览器打印）和 HTML 导出
- ✅ **云端账号体系**：须使用管理员开通的账号登录，60 秒心跳封禁即时生效，断网 24h 宽限
- ✅ **云端托管模型**：管理员统一配置 API Key 发布模型模板，客户无需自备 Key 即可用 AI
- ✅ **Token 日额度**：每人每日用量上限，管理后台用量统计页可提升整体或个人额度，当日即时生效

> 说明：BOSS 直聘服务条款不允许自动化操作，本项目仅供学习交流。请合理控制频率，账号风险自担。

---

## 一、依赖准备（首次运行必读）

### 1. Python 3.10+

> Windows 上注意与自带的旧版 Python 区分，**必须**安装 Python 3。

- 下载：<https://www.python.org/downloads/>
- 安装时勾选 **"Add Python to PATH"**
- 验证：

  ```powershell
  python --version   # 应显示 3.10 或更高
  ```

### 2. Node.js 18+

建议 18 或更高版本（LTS 优先）。

### 3. Chrome 内核（可选）

应用**不要求用户安装 Chrome**：打包时会把 Chrome for Testing 一并内置（官方 Chrome 二进制，允许随产品分发），
所以用户装完即用。运行时按「系统设置 → 浏览器内核」解析：

- **自动（推荐）**：本机装了 Google Chrome 就用本机（版本最新），没装就用内置；
- **仅本机 Chrome** / **仅内置 Chrome**：强制走某一边，缺失时自动回退并给出提示。

开发期直接用本机 Chrome 即可；要验证「用户零安装」这条路径，先执行 `npm run build:browser:update` 把内置内核拉下来（约 400 MB）。

---

## 二、安装项目依赖

打开 PowerShell，进入项目目录：

```powershell
cd <项目根目录>    # 例如 d:\my_project\ai_boos\auto-resume
```

### 1. 前端 / Electron 依赖

```powershell
npm run install:all
```

### 2. Python 依赖（建议虚拟环境）

```powershell
cd backend
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
# 可选：仅在开发期想用 patchright 自带浏览器时需要
python -m patchright install chromium
cd ..
```

> 运行时不依赖这一步：内核由「浏览器内核」设置解析（本机 Chrome 优先，内置 Chrome for Testing 兜底）。

---

## 三、启动开发模式

```powershell
npm run dev
```

会同时启动三个进程：

| 名称       | 端口 / 说明                            |
| ---------- | -------------------------------------- |
| `PY`       | Python FastAPI（127.0.0.1:8765）       |
| `VITE`     | React 前端开发服务器（127.0.0.1:5173） |
| `ELECTRON` | Electron 桌面壳，加载前端              |

Electron 窗口出现后，你就能看到主界面。

> 如果 PowerShell 提示 `python` 命令找不到，需要确认 Python 3 已加入 PATH，重启终端再试。

---

## 四、使用流程

> 首次启动客户端需登录云端账号（由管理员在后台开通），登录后方可使用打招呼与简历 Agent 功能。

### 4.1 自动打招呼

1. **新建账号任务**：左上角「+ 新建账号任务」按钮

   - 任务别名：随便起一个，用于区分账号（如「账号 A - Python 后端」）
   - 关键词：BOSS 搜索框里的内容
   - 其他筛选项：可选
   - 招呼语：可留空（用 BOSS 默认），也可写多条（每行一条，每次随机选一条更像真人）
   - 间隔秒数 / 每日上限：默认 30s / 10 次

2. **点击「开始」**：会弹出一个独立的 Chromium 窗口

   - 第一次需要自己手动登录（扫码或账密均可）
   - 登录成功后程序自动跳转到搜索页，开始打招呼
   - 之后再次启动同一个任务，**会复用上次的 cookie 自动登录**

3. **添加更多账号**：再次「新建任务」用不同的别名 → 点击「开始」会弹出**另一个独立**的浏览器窗口，账号互不污染

4. **暂停 / 继续 / 停止**：在任务卡片上操作

5. **查看进度**：点击任务卡片进入详情页，可看到：
   - 实时运行日志（WebSocket 推送）
   - 今日已招呼列表

### 4.2 简历 Agent

1. **进入简历 Agent**：侧边栏点击「简历 Agent」

2. **创建/选择岗位**：在左侧岗位面板填写岗位名称与描述，AI 会自动提取关键要求

3. **上传简历**：
   - 支持 PDF / Word / 图片，AI 自动解析生成 HTML 简历
   - 支持批量导入，进度实时显示
   - 也可通过「AI 生成简历」从零创建

4. **AI 对话编辑**：在右侧对话面板用自然语言指令修改简历
   - 点击「元素选择」按钮，在预览中拾取 DOM 元素标签插入对话，精准定位修改区域
   - 对话支持流式输出，实时查看修改效果

5. **简历评估**：点击「岗位匹配评估」，AI 基于能力模型分析简历与岗位的匹配度

6. **重新排版**：对简历进行 AI 驱动的样式重排

7. **导出**：
   - **导出 PDF**：通过系统浏览器打开简历文件并打印为 PDF（Electron 环境）
   - **导出 HTML**：下载原始 HTML 文件

---

## 五、目录结构

```
auto-resume/
├── package.json              # 根：electron + dev 脚本
├── electron/                 # Electron 主进程
│   ├── main.cjs              # 含 openLocalFileAndPrint IPC（PDF导出）
│   └── preload.cjs
├── frontend/                 # React + Vite + TS + Tailwind
│   ├── package.json
│   └── src/
│       ├── App.tsx
│       ├── api/
│       │   ├── client.ts     # REST + WebSocket 客户端
│       │   └── agentApi.ts   # 简历 Agent API（CRUD/上传/对话/SSE流式）
│       ├── store/useTasks.ts
│       └── components/
│           ├── Sidebar.tsx
│           ├── TopNav.tsx
│           ├── ModelManagement.tsx
│           ├── AddModelModal.tsx
│           ├── AICopyPage.tsx
│           ├── DashboardTasks.tsx
│           ├── QuickActions.tsx
│           ├── ResumeAgentCard.tsx
│           ├── StatsGrid.tsx
│           ├── WelcomeBanner.tsx
│           ├── NewTaskModal.tsx
│           ├── TaskCard.tsx
│           ├── TaskDetail.tsx
│           └── StatusBadge.tsx
│           └── resume/                   # 简历 Agent 模块
│               ├── ResumeAgentPage.tsx   # 主页面（三栏布局）
│               ├── JobPanel.tsx          # 岗位管理
│               ├── ResumePanel.tsx       # 简历列表/上传/批量管理
│               ├── ChatPanel.tsx         # AI 对话编辑
│               ├── EvaluationPanel.tsx   # 岗位匹配评估
│               ├── ModelSelector.tsx     # AI 模型选择
│               ├── GenerateResumeModal.tsx
│               ├── RestyleResumeModal.tsx
│               ├── AssistantMessageRenderer.tsx
│               ├── ui.tsx               # 共享 UI 组件库
│               └── editor/              # 简历编辑器
│                   ├── ResumeEditor.tsx  # iframe预览/源码/元素拾取/PDF导出
│                   ├── DomTagExtension.tsx  # Tiptap DOM标签节点
│                   └── render.ts
├── cloud-backend/            # 云端管控后端（账号 / 模型托管 / 额度 / 版本发布）
│   ├── app/api/              # auth / admin(用户·额度·用量) / models(模板·代理) / releases
│   ├── app/core/quota.py     # token 额度：原子预留 + 实际用量结转
│   ├── scripts/              # create_admin 等运维脚本
│   └── static/admin.html     # 管理后台（零构建单页）
├── scripts/                  # 打包辅助脚本（浏览器拷贝 / 云端地址注入）
└── backend/                  # Python FastAPI + Playwright
    ├── requirements.txt
    └── app/
        ├── main.py
        ├── api/
        │   ├── tasks.py            # REST + WebSocket 路由
        │   └── resume_agent.py     # 简历 Agent 全部 API
        ├── core/{config,logger}.py
        ├── data/
        │   ├── competency_models.json    # 能力模型定义
        │   └── interview_question_bank.json
        ├── schemas/
        │   ├── task.py             # Pydantic DTO
        │   ├── resume_models.py    # 简历数据模型
        │   └── resume_schemas.py   # 简历 API Schema
        └── services/
            ├── boss_automator.py   # 核心：列表抓取 + 自动打招呼
            ├── task_manager.py     # 多任务编排
            ├── storage.py          # SQLite：任务定义 + 已招呼幂等
            ├── resume_db.py        # 简历数据库操作
            ├── resume_parser.py    # 简历文件解析
            ├── resume_provider.py  # 简历生成/排版/评估/对话
            ├── resume_html.py      # HTML 渲染
            └── resume_workspace.py # 文件工作区管理
```

数据存放：

- `backend/data/profiles/<task_id>/` 每个任务的浏览器 profile（cookie 等）
- `backend/data/auto_resume.sqlite` 任务与已招呼记录
- `backend/data/resumes/` 简历文件工作区（HTML/PDF/上传文件）
- `backend/data/auto_resume.sqlite` 简历数据（简历、岗位、对话记录）
- `backend/logs/<task_id>.log` 文件日志

这些目录**不会**被 git 追踪；`cloud-backend/cloud.db` 与 `.env`（含密钥）同样不入版本库。

---

## 六、云服务（cloud-backend）

客户端与云端解耦：桌面端本地跑 FastAPI + Playwright，账号、模型托管、额度与版本推送由独立的 `cloud-backend`（FastAPI）承担。

- **账号体系**：管理员后台创建用户并分发；60s 心跳使封禁近实时生效，断网 24 小时宽限
- **模型托管**：后台配置模型模板（Base URL / API Key / 上下文参数）并发布，客户端一键导入，AI 请求经云端代理转发，客户无需自备 API Key
- **Token 日额度**：每用户每日用量上限，按「预留 + 实际结转」计费；额度优先级 个人 > 整体默认 > 环境变量 `DAILY_TOKEN_QUOTA`，管理后台「用量统计」页可实时提升整体或个人额度
- **版本推送**：草稿 → 发布 → 撤回，支持强制更新横幅，下载走外部链接
- **管理后台**：`http://<server>:8000/admin`，部署步骤与完整 API 见 [cloud-backend/README.md](./cloud-backend/README.md)

云端本地开发：

```powershell
cd cloud-backend
pip install -r requirements.txt
Copy-Item .env.example .env   # 修改 JWT_SECRET 后方可启动
python run.py                 # 默认 0.0.0.0:8000；客户端开发模式自动连 127.0.0.1:8000
```

打包分发时通过环境变量把安装包指向正式云端：

```powershell
$env:AUTORESUME_CLOUD_URL="https://your-cloud-domain"
$env:CSC_IDENTITY_AUTO_DISCOVERY="false"
npm run dist:win
```

---

## 七、常见问题

**Q1. 打招呼按钮点不到 / 选择器失效？**
BOSS 前端会改 DOM。`backend/app/services/boss_automator.py` 里的选择器（`.start-chat-btn` / `.dialog-container textarea` 等）可能需要按当前页面调整。日志里会有 `打招呼失败` 提示。

**Q2. 提示"登录超时"？**
默认等待登录 10 分钟。如需更长，调 `boss_automator._wait_for_login(timeout_seconds=...)`。

**Q3. 想改成隐藏浏览器（headless）？**
不推荐——首次必须登录、且 BOSS 风控对 headless 较敏感。如确实要，把 `boss_automator._launch` 中的 `headless=False` 改 `True`。

**Q4. 怎么彻底退出某个账号？**
删除任务时浏览器 profile 会保留。如需重新登录，手动删除 `backend/data/profiles/<task_id>/`。

---

## 八、生产打包

> 浏览器二进制（Chromium）是平台专属，**Windows 包必须在 Windows 上打，macOS 包必须在 macOS 上打**，不能交叉编译。

### 8.1 Windows（在 Windows 上）

```powershell
$env:AUTORESUME_CLOUD_URL="https://agentht.jwdo.top"
$env:CSC_IDENTITY_AUTO_DISCOVERY="false"
npm run dist:win
```

产物：

| 路径                                       | 用途                                  |
| ------------------------------------------ | ------------------------------------- |
| `release/BOSS自动招呼助手-Setup-0.1.0.exe` | NSIS 安装包（双击安装）               |
| `release/win-unpacked/`                    | 解压版（直接跑里面的 .exe，不用安装） |

### 8.2 macOS（在 Mac 上）

依赖一次性准备：

```bash
cd backend
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
pip install pyinstaller==6.10.0
cd ..
npm run install:all
# 首次打包或需要升级内置内核时执行（拉取当前 Chrome for Testing stable）
npm run build:browser:update
```

打包：

```bash
# 同时出 Intel(x64) 和 Apple Silicon(arm64) 的 .dmg + .zip
npm run dist:mac

# 只打当前架构 + dmg
npm run dist:mac:dmg

# 只想要解压目录（调试时用，最快）
npm run dist:mac:dir
```

产物：

| 路径                                       | 用途                            |
| ------------------------------------------ | ------------------------------- |
| `release/BOSS自动招呼助手-0.1.0-x64.dmg`   | Intel Mac 安装镜像              |
| `release/BOSS自动招呼助手-0.1.0-arm64.dmg` | Apple Silicon 安装镜像          |
| `release/mac-arm64/BOSS自动招呼助手.app`   | 解压版 .app（直接拖进去就能跑） |

### 8.3 安装与首次运行注意

**Windows**：未签名，SmartScreen 会拦截，点「更多信息 → 仍要运行」。

**macOS**：未做 Apple 公证，首次启动会提示「已损坏 / 无法验证开发者」。两种解决：

```bash
# 方法 A：右键点 .app → 打开 → 仍然打开（一次后系统会记住）

# 方法 B：直接清掉 quarantine 标记（推荐）
xattr -dr com.apple.quarantine "/Applications/BOSS自动招呼助手.app"
```

### 8.4 数据目录

打包后的应用，用户数据（浏览器 profile / SQLite / 日志）写在：

| 平台    | 路径                                        |
| ------- | ------------------------------------------- |
| Windows | `%APPDATA%\AutoResume\`                     |
| macOS   | `~/Library/Application Support/AutoResume/` |
| Linux   | `~/.local/share/AutoResume/`                |

卸载或重装应用都不会清掉数据；想重新登录某账号就删对应的 `profiles/<task_id>/` 即可。

## 直接下载可运行包（windows）

链接: https://yun.139.com/shareweb/#/w/i/2wFGv9wgjDo0o
复制内容打开移动云盘PC客户端，操作更方便哦
