"""全局配置：路径、默认参数。

数据目录优先级：
  1. 环境变量 AUTORESUME_DATA_DIR（打包后由 run_server.py 注入到 %APPDATA%/AutoResume）
  2. 项目根 backend/data（开发期默认）
"""
from __future__ import annotations

import json
import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parents[2]
_env_data = os.environ.get("AUTORESUME_DATA_DIR")
DATA_DIR = Path(_env_data) if _env_data else BASE_DIR / "data"
PROFILES_DIR = DATA_DIR / "profiles"
LOGS_DIR = DATA_DIR / "logs"
WORKSPACE_DIR = DATA_DIR / "workspace"
RESUME_STORE_DIR = DATA_DIR / "resume_store"
AVATARS_DIR = DATA_DIR / "avatars"
GREET_IMAGES_DIR = DATA_DIR / "greet_images"
DEBUG_LOGS_DIR = DATA_DIR / "debug_logs"
DB_PATH = DATA_DIR / "auto_resume.sqlite"
RESUME_DB_PATH = DATA_DIR / "resume_agent.db"

DATA_DIR.mkdir(parents=True, exist_ok=True)
PROFILES_DIR.mkdir(parents=True, exist_ok=True)
LOGS_DIR.mkdir(parents=True, exist_ok=True)
WORKSPACE_DIR.mkdir(parents=True, exist_ok=True)
RESUME_STORE_DIR.mkdir(parents=True, exist_ok=True)
AVATARS_DIR.mkdir(parents=True, exist_ok=True)
GREET_IMAGES_DIR.mkdir(parents=True, exist_ok=True)
DEBUG_LOGS_DIR.mkdir(parents=True, exist_ok=True)

DEFAULT_INTERVAL_SECONDS = 5
DEFAULT_DAILY_LIMIT = 10
DEFAULT_CLICK_DELAY_SECONDS = 5  # 点开左侧岗位 → 等多久 → 点右侧「立即沟通」
BOSS_HOME = "https://www.zhipin.com/"
BOSS_SEARCH_URL = "https://www.zhipin.com/web/geek/job"
BOSS_CHAT_URL = "https://www.zhipin.com/web/geek/chat"
ZHILIAN_HOME = "https://www.zhaopin.com/"
ZHILIAN_SOU_URL = "https://www.zhaopin.com/sou/"

# 云端管控服务器地址解析优先级：
# 1. 环境变量 AUTORESUME_CLOUD_URL（最高优先，打包/开发均可覆盖）
# 2. 开发模式（无 AUTORESUME_API_TOKEN）→ 本地开发用云端服务 127.0.0.1:8000
# 3. 打包形态 → 构建期固化的 electron/cloud-config.json，兜底正式云端
_project_root = BASE_DIR.parent


def _read_cloud_config_url() -> str | None:
    for rel in ("electron/cloud-config.json", "cloud-config.json"):
        cfg_path = _project_root / rel
        try:
            if cfg_path.exists():
                cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
                url = (cfg.get("cloudUrl") or "").strip()
                if url:
                    return url
        except (OSError, ValueError, AttributeError):
            pass
    return None


_api_token = os.environ.get("AUTORESUME_API_TOKEN", "")
_env_cloud_url = os.environ.get("AUTORESUME_CLOUD_URL")
if _env_cloud_url:
    CLOUD_SERVER_URL = _env_cloud_url
elif not _api_token:
    # 开发模式：uvicorn 手动启动（无令牌注入），一律走本地云端服务
    CLOUD_SERVER_URL = "http://127.0.0.1:8000"
else:
    CLOUD_SERVER_URL = _read_cloud_config_url() or "https://agentht.jwdo.top"

# 本地 sidecar 访问令牌：Electron 主进程每次启动随机生成并经环境变量注入。
# 为空表示开发模式（uvicorn 手动启动），此时跳过令牌校验。
API_TOKEN: str = os.environ.get("AUTORESUME_API_TOKEN", "")

# 应用版本号（Electron 打包时注入 package.json 的 version，用于更新检查对比）
APP_VERSION = os.environ.get("AUTORESUME_APP_VERSION", "0.0.0-dev")
