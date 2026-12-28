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
PlatformKey = Literal["boss", "zhilian", "job51", "liepin"]
# 多平台投递节奏：parallel 同时并行，serial 按计划勾选顺序轮投
ExecMode = Literal["parallel", "serial"]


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
    # ── 以下为详情页二次过滤（列表卡片信息不全，点开详情后再判断，避免浪费招呼次数） ──
    filter_dead_hr: bool = Field(default=False, description="跳过不活跃 HR（活跃度文案命中「年」「半年」等）")
    dead_hr_keywords: List[str] = Field(default_factory=list, description="自定义不活跃文案关键词；为空时用默认（年、半年）")
    min_salary_k: Optional[int] = Field(default=None, ge=0, le=500, description="期望最低月薪（K），如 10 表示 10K；岗位月薪下限低于该值则跳过。面议/解析失败不过滤")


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


class PlatformTarget(BaseModel):
    """投递计划中的一个平台目标：勾选哪些平台、每个平台投哪份简历与独立条件。"""
    platform: PlatformKey
    enabled: bool = True
    daily_limit: int = Field(default=50, ge=1, le=2000, description="该平台今日投递/招呼目标")
    sub_tasks: List[SubTask] = Field(default_factory=list, description="该平台下的关键词/城市/筛选子任务")
    resume_name: Optional[str] = Field(default=None, description="平台账号内简历名称；空=账号默认简历（BOSS 走默认简历+可选图片简历）")
    greet_image: Optional[str] = Field(default=None, description="BOSS 招呼后自动追加的图片简历文件名")
    greetings: List[str] = Field(default_factory=list, description="BOSS 自定义招呼语；空则用计划级招呼语")
    ai_config: Optional[AIConfig] = Field(default=None, description="该平台 AI 配置；空则沿用计划级 ai_config")
    interval_seconds: Optional[int] = Field(default=None, ge=5, le=600, description="该平台动作间隔秒数；空则沿用计划级间隔")


class TaskCreate(BaseModel):
    """新建/编辑任务负载。

    多平台模式传 platforms（每个平台独立子任务/简历/上限）；
    老前端只传 platform + sub_tasks（或 filter）时自动包装为单平台目标，行为完全不变。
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
    resume_name: Optional[str] = Field(default=None, description="智联等平台投递时使用的简历名称；空=用账号默认简历（自动）")
    platforms: List[PlatformTarget] = Field(default_factory=list)
    exec_mode: ExecMode = Field(default="parallel", description="parallel=多平台同时并行；serial=按勾选顺序轮投")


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
    platforms: List[PlatformTarget] = Field(default_factory=list)
    exec_mode: ExecMode = "parallel"


def build_platform_targets(info: TaskInfo) -> List[PlatformTarget]:
    """运行时统一入口：多平台计划返回 platforms；老单平台任务包装成单元素列表。"""
    if info.platforms:
        return info.platforms
    return [PlatformTarget(
        platform=info.platform,
        enabled=True,
        daily_limit=info.daily_limit,
        sub_tasks=list(info.sub_tasks),
        resume_name=info.resume_name,
        greet_image=info.greet_image,
        greetings=list(info.greetings or []),
        ai_config=info.ai_config,
        interval_seconds=info.interval_seconds,
    )]
