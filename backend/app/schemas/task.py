"""任务相关的数据传输对象（DTO）。

注意：本模块刻意不使用 `from __future__ import annotations`。
Pydantic v2 在 PEP 563 延迟注解模式下，如果声明 `Optional[X] = None` 且 X 是同模块内的另一个 BaseModel，
有时会因解析上下文错乱把字段误判为 required（曾出现 422 missing 错误）。直接使用真实类型最稳。
"""
from typing import List, Literal, Optional
from pydantic import BaseModel, Field

TaskStatus = Literal[
    "idle",          # 已创建未启动（未登录或上次正常退出）
    "launching",     # 浏览器启动中
    "awaiting_login",# 等待用户扫码/账密登录
    "logged_in",     # 登录已完成，浏览器已关闭，可启动自动化
    "running",       # 正在执行打招呼/投递循环
    "paused",        # 用户暂停
    "stopped",       # 用户停止
    "finished",      # 当日打满
    "error",         # 出错
]

# 支持的招聘平台；老数据无 platform 字段时按 "boss" 处理
PlatformKey = Literal["boss", "zhilian"]


class JobFilter(BaseModel):
    """岗位筛选条件，全部可选。"""
    keyword: str = Field(..., description="搜索关键词，如 Python 后端")
    city: Optional[str] = Field(None, description="城市名，如 深圳；为空表示全国")
    city_boss: Optional[str] = Field(None, description="BOSS 城市码（切平台时保留，避免与智联城市互相覆盖）")
    city_zhilian: Optional[str] = Field(None, description="智联城市名（切平台时保留，避免与 BOSS 城市互相覆盖）")
    salary: Optional[str] = Field(None, description="BOSS salary 参数，如 405 表示 10-20k")
    experience: Optional[str] = Field(None, description="工作经验，BOSS experience 参数")
    degree: Optional[str] = Field(None, description="学历，BOSS degree 参数")
    scale: Optional[str] = Field(None, description="公司规模，BOSS scale 参数")
    exclude_keywords: List[str] = Field(default_factory=list, description="黑名单关键词，岗位/公司名命中则跳过")


class SubTask(BaseModel):
    """单条搜索条件 + 该条件下要打招呼的次数。"""
    filter: JobFilter
    limit: int = Field(10, ge=1, le=200, description="该子任务在今日内打招呼的目标次数")


class AIConfig(BaseModel):
    """AI 招呼语生成配置。

    enabled 与 match_enabled 是两个相互独立的开关：
      - enabled：是否用 AI 生成的文案作为招呼语（关闭则用默认招呼语）
      - match_enabled：是否让 AI 判断 JD 是否匹配并跳过不匹配岗位
    两者可任意组合，只要有一个为真就会调用 AI（需配置 provider/model）。
    """
    enabled: bool = Field(default=False, description="是否启用 AI 生成招呼语")
    match_enabled: bool = Field(default=False, description="是否启用 AI 匹配筛选（判断 JD 是否匹配并跳过不匹配岗位），独立于生成招呼语")
    provider: str = Field(default="deepseek", description="AI 提供商：deepseek/glm/qwen/openai")
    api_key: str = Field(default="", description="API Key")
    base_url: str = Field(default="", description="API Base URL，留空按 provider 自动填充")
    model: str = Field(default="", description="模型名，留空按 provider 自动填充")
    resume: str = Field(default="", description="个人简介/技能摘要，用于生成更有针对性的招呼语")
    expect_jd: str = Field(default="", description="期望岗位描述，AI 会将实际 JD 与此描述比对判断是否匹配")


class TaskCreate(BaseModel):
    """新建/编辑任务负载。

    sub_tasks 至少 1 条；filter/daily_limit 仅作老前端兼容字段。
    """
    platform: PlatformKey = "boss"
    name: str
    sub_tasks: List[SubTask] = []
    filter: Optional[JobFilter] = None  # 兼容老前端：只传 filter 时后端会包成单子任务
    greetings: List[str] = []
    interval_seconds: int = Field(default=5, ge=5, le=600)
    daily_limit: int = Field(default=50, ge=1, le=2000)
    click_delay_seconds: int = Field(default=5, ge=0, le=30)
    ai_config: Optional[AIConfig] = None
    greet_image: Optional[str] = Field(default=None, description="AI 招呼语发送成功后自动追加发送的固定图片（greet_images 目录下的文件名）")
    resume_name: Optional[str] = Field(default=None, description="智联投递时使用的简历名称；空=用账号默认简历（自动）")


class TaskInfo(BaseModel):
    id: str
    platform: PlatformKey = "boss"
    name: str
    status: TaskStatus
    sub_tasks: List[SubTask] = Field(default_factory=list)
    filter: Optional[JobFilter] = None
    greetings: List[str]
    interval_seconds: int
    daily_limit: int
    click_delay_seconds: int = 5
    sent_today: int = 0
    current_sub_index: int = 0
    skipped_today: int = 0
    last_msg: Optional[str] = None
    last_url: Optional[str] = None
    has_login: bool = False
    created_at: str
    ai_config: Optional[AIConfig] = None
    greet_image: Optional[str] = None
    resume_name: Optional[str] = None
