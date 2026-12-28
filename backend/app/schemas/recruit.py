"""BOSS 招聘助手（HR 端）数据模型。

与求职者投递模型（schemas/task.py 的 JobFilter / TaskCreate）完全隔离：
- 这里面向「企业招聘者在 BOSS 上筛选牛人 / 处理新招呼」；
- 候选人主键使用 BOSS 的 encryptGeekId / expectId / friendId，而不是求职岗位 job_key。
"""
from typing import List, Literal, Optional
from uuid import uuid4

from pydantic import BaseModel, Field

from .task import AIConfig

RecruitSourceMode = Literal["recommend", "search", "greeting"]
RecruitExecMode = Literal["dry_run", "auto_greet"]


class RecruitDimension(BaseModel):
    """精评打分维度：weight 即该维度满分，全部维度满分之和归一化为 100。"""

    key: str
    name: str
    weight: int = Field(ge=0, le=100)
    description: str = ""


class MustRule(BaseModel):
    """第一阶段列表级粗筛规则（G1–G6，0 模型成本）。

    默认不启用年龄/性别硬淘汰（就业公平与合规考虑），也不因列表字段缺失而误杀。
    """

    enabled: bool = True
    min_degree: str = "大专"  # 不限 / 高中 / 中专 / 大专 / 本科 / 硕士 / 博士
    degree_relaxable: bool = True  # 低一档学历可放宽，但扣分
    degree_relax_deduction: int = Field(default=5, ge=0, le=50)
    min_years: float = Field(default=0, ge=0, le=50)  # 最低正式工作年限（不含实习）
    cities: List[str] = Field(default_factory=list)  # 可接受期望城市关键词；空=不限
    salary_gate_basis: Literal["min", "max"] = "min"  # min: 期望下限<=预算（宽）；max: 期望上限<=预算（严）
    max_salary_k: Optional[float] = Field(default=None, ge=0, le=500)  # 岗位预算上限 K；空则用职位薪资上限
    salary_float_ratio: float = Field(default=0.1, ge=0, le=1.0)  # 容忍上浮比例，超出但留言说可谈则转人工
    exclude_status: List[str] = Field(default_factory=lambda: ["暂不考虑"])
    exclude_keywords: List[str] = Field(default_factory=list)  # 求职意向排除词
    required_directions: List[str] = Field(default_factory=list)  # 意向职位需包含任一方向词；空=不限
    skip_already_contacted: bool = True
    manual_review_keywords: List[str] = Field(
        default_factory=lambda: ["薪资可谈", "随时到岗", "可议", "可商量", "期望可谈"]
    )  # 留言软例外：命中时薪资/城市/到岗限制转人工复核而非直接淘汰


class RecruitThresholds(BaseModel):
    """百分制分级阈值（S/A/B/C/D）。"""

    s_min: int = Field(default=80, ge=1, le=100)
    a_min: int = Field(default=65, ge=1, le=100)
    b_min: int = Field(default=50, ge=1, le=100)
    c_min: int = Field(default=35, ge=1, le=100)


class RecruitJobUpsert(BaseModel):
    id: Optional[str] = None
    boss_job_id: str = ""  # BOSS encryptJobId；手动创建可为空
    name: str
    city: str = ""
    salary_desc: str = ""
    jd_text: str = ""
    must: MustRule = Field(default_factory=MustRule)
    dimensions: List[RecruitDimension] = Field(default_factory=lambda: default_dimensions_for_kind("general"))
    thresholds: RecruitThresholds = Field(default_factory=RecruitThresholds)
    short_stint_penalty: int = Field(default=10, ge=0, le=50)  # 近两段工作每段 <12 个月扣分
    conflict_penalty: int = Field(default=15, ge=0, le=50)  # 履历时间线矛盾扣分（双方原文均核实才扣）
    greeting_template: str = "您好，看到您在{direction}方面的经历，和我们{job}比较匹配。方便发一份简历过来吗？我这边可以同步看下细节。"
    auto_greeting: bool = False  # True: 自动打招呼时结合简历亮点用 AI 生成一句开场白（模板兜底）
    source: str = "manual"  # manual / boss_sync

    def ensure_local_id(self) -> str:
        if self.id:
            return self.id
        if self.boss_job_id:
            return f"boss_{self.boss_job_id}"
        return f"rj_{uuid4().hex[:12]}"


class RecruitJob(RecruitJobUpsert):
    id: str
    created_at: str = ""
    updated_at: str = ""


class RecruitTaskCreate(BaseModel):
    name: str = ""
    job_ref: str  # 关联 hr_jobs.id；新招呼模式下也是默认规则模板，会话匹配到其它在招职位时自动切换规则
    source_mode: RecruitSourceMode = "recommend"
    keywords: str = ""  # 搜索模式关键词
    city_code: str = "-2"  # BOSS 城市码，-2 全国
    experience: str = "-1,-1"
    degree: str = "-1,-1"
    salary: str = "-1,-1"
    activeness: int = 0
    max_list_count: int = Field(default=80, ge=10, le=500)  # 列表最多采集多少候选人
    round_candidate_limit: int = Field(default=20, ge=1, le=100)  # 本轮最多进入精评/触达多少人（首轮建议 3-5）
    exec_mode: RecruitExecMode = "dry_run"  # dry_run 只筛选评分入库；auto_greet 对达线者自动打招呼
    enable_llm_score: bool = True  # False 则用纯规则预估分，0 模型成本
    auto_contact_min_score: int = Field(default=75, ge=0, le=100)  # auto_greet 触发分数线（且须 stage1=pass 非 review）
    max_resume_reads: int = Field(default=50, ge=1, le=300)  # 本次最多新打开多少份简历（读缓存不计）
    max_greets: int = Field(default=30, ge=0, le=200)
    daily_greet_limit: int = Field(default=80, ge=1, le=1000)  # 跨任务持久化的每日打招呼硬上限
    interval_seconds: int = Field(default=18, ge=15, le=180)  # 候选人处理间隔（另有 0-6s 随机抖动，不低于 15s）
    cooldown_every: int = Field(default=40, ge=5, le=200)  # 每连续处理 N 人进入冷却
    cooldown_minutes: int = Field(default=30, ge=1, le=120)
    daily_search_limit: int = Field(default=30, ge=1, le=200)  # 搜索关键词提交次数日上限
    ai_config: Optional[AIConfig] = None  # 文本精评模型（cloud:<id> / custom:<id>）
    vision_provider: str = ""  # 多模态兜底模型（cloud:<id> 或 custom:<id>）；空则自动选多模态模型
    vision_model: str = ""
    allow_mark_read_in_greeting: bool = False  # 新招呼模式下是否允许点开未读会话（会触发已读）；默认 False 用只读接口


def default_dimensions_for_kind(kind: str) -> List[RecruitDimension]:
    """岗位类型默认评分维度模板（总分 100），参考字节 jd-optimization 岗位模板与招聘实证权重。"""
    presets = {
        "tech": [
            ("tech_stack", "技术能力与栈匹配", 35, "核心技术栈、工具链与岗位要求的重合度和深度"),
            ("project_exp", "项目经验与落地深度", 30, "是否独立负责完整模块/系统、可量化成果、业务复杂度"),
            ("learning_problem", "学习能力与问题排查", 15, "新技术学习、复杂问题定位与解决能力"),
            ("education", "学历与专业背景", 10, "学历、专业与岗位匹配度"),
            ("stability_fit", "稳定性与薪资地点", 10, "跳槽频率、稳定性、期望薪资与地点匹配"),
        ],
        "ai": [
            ("algo_ability", "算法能力", 35, "机器学习/深度学习/LLM 算法理解与建模能力"),
            ("math_theory", "数学与理论基础", 25, "数学基础、论文复现与原理理解"),
            ("proj_paper", "项目与论文落地", 20, "有成果支撑的算法项目、论文或工程化落地经验"),
            ("coding_eng", "编程与工程能力", 15, "代码工程化、框架应用、性能与部署能力"),
            ("stability_fit", "薪资地点与稳定性", 5, "期望薪资、地点与稳定性匹配"),
        ],
        "function": [
            ("professional", "专业业务能力", 30, "岗位核心专业知识与技能熟练度"),
            ("exp_result", "经验与业绩成果", 25, "相关工作年限、职能场景经验与可量化业绩"),
            ("collaboration", "沟通与协作执行", 15, "跨部门协作、流程推进与执行力"),
            ("education", "学历与专业", 15, "学历层次与专业对口程度"),
            ("stability_fit", "稳定性与薪资地点", 15, "稳定性、期望薪资与工作城市匹配"),
        ],
        "general": [
            ("skill_match", "技术栈与岗位方向", 25, "岗位方向与核心技能关键词重合度"),
            ("project_impact", "项目与业务成果", 25, "职责描述深度、独立闭环交付与量化结果"),
            ("experience_relevance", "经验年限与相关性", 15, "正式工作年限与相关行业经验匹配度"),
            ("education", "学历与专业背景", 10, "学历、学校与专业匹配度"),
            ("stability", "职业稳定性", 10, "近两段在职时长与跳槽频率"),
            ("salary_city_fit", "薪资与地点匹配", 10, "期望薪资与预算、期望城市与工作城市匹配"),
            ("activity_willingness", "活跃度与求职意愿", 5, "牛人活跃状态与留言沟通意愿"),
        ],
    }
    chosen = presets.get(kind, presets["general"])
    return [RecruitDimension(key=k, name=n, weight=w, description=d) for k, n, w, d in chosen]
