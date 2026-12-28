"""BOSS 招聘助手（HR 端）任务执行体。

复用 BasePlatformAutomator 的浏览器启动、招聘者登录等待、暂停/停止控制与快照/清理；
使用独立浏览器 profile（boss_recruiter），绝不与求职者投递端（platform_boss）共享 Cookie。

执行纪律：
- 先一次性把列表候选人采集到内存再逐个读简历（因为官方在线简历查看器会在聊天页弹窗打开）；
- 粗筛 reject 0 模型成本、不读简历直接入库；
- 简历缓存命中不重复打开也不计入 max_resume_reads；LLM 结果已有缓存且本次命中简历缓存时复用不重复烧钱；
- 写动作（首次打招呼/回复新招呼）先预约幂等，结果 unknown 绝不自动重发，连续 2 次 unknown 熔断自动触达；
- 滑块/安全验证或接口风控码 → 打开持久化停止闩锁并终止任务，需人工核实后手动清除。
"""
from __future__ import annotations

import asyncio
import hashlib
import random
from typing import Any, Awaitable, Callable, Optional

from ...core.logger import get_logger
from ...schemas.recruit import RecruitTaskCreate, default_dimensions_for_kind
from ...schemas.task import JobFilter, SubTask
from ..platforms.base import BasePlatformAutomator
from . import boss_hr_actions as actions
from . import boss_hr_pages as pages
from . import recruit_store as store
from . import screener
from .boss_hr_collector import (
    collect_greetings,
    collect_recommend,
    collect_search,
    resolve_job_for_candidate,
    sync_boss_jobs,
)
from .boss_hr_resume import fetch_online_resume

HR_PROFILE_KEY = "boss_recruiter"

OnLog = Callable[[dict], Awaitable[None]]
OnStatus = Callable[[str, dict], Awaitable[None]]


class _StoppedByUser(Exception):
    pass


def _default_stats() -> dict:
    return {
        "list_total": 0,
        "stage1_pass": 0,
        "stage1_review": 0,
        "stage1_reject": 0,
        "scored": 0,
        "cache_hit": 0,
        "resume_new_reads": 0,
        "greets_sent": 0,
        "greets_unknown": 0,
        "actions_done": 0,
        "tier_counts": {"S": 0, "A": 0, "B": 0, "C": 0, "D": 0},
    }


def dedupe_cards(cards: list[dict]) -> list[dict]:
    """按候选人稳定键去重，合并时优先保留非空字段（先出现顺序保留）。"""
    merged: dict[str, dict] = {}
    order: list[str] = []
    for raw in cards or []:
        if not isinstance(raw, dict):
            continue
        c = dict(raw)
        if not c.get("encrypt_geek_id") and not c.get("expect_id") and not c.get("friend_id") and not c.get("name"):
            continue
        ck = store.candidate_key(c)
        c["cand_key"] = ck
        if ck not in merged:
            merged[ck] = c
            order.append(ck)
        else:
            old = merged[ck]
            for k, v in c.items():
                if k not in old or old[k] in (None, "", [], {}):
                    if v not in (None, "", [], {}):
                        old[k] = v
    return [merged[k] for k in order]


def merge_synced_jobs_into_store(synced_jobs: list[dict]) -> dict:
    """把 BOSS 同步来的在招职位合并进本地职位库：保留本地已有 Must/维度/阈值配置，不覆盖用户自定义规则。

    匹配顺序：boss_job_id 相同的本地职位 → 更新基本资料；没有 boss_job_id 但名字与薪资完全相同且 id 是本地手动建的 → 补充 boss_job_id。
    返回 {added, updated, total}。
    """
    added = 0
    updated = 0
    for sj in synced_jobs or []:
        bj = str(sj.get("boss_job_id") or "").strip()
        name = str(sj.get("name") or "").strip()
        if not name:
            continue
        existing = store.get_job_by_boss_id(bj) if bj else None
        if existing is None:
            # 尝试关联同名手动创建职位
            for j in store.list_jobs():
                if not j.get("boss_job_id") and j.get("name") == name and (not sj.get("city") or j.get("city") in ("", sj.get("city"))):
                    existing = j
                    break
        salary_desc = str(sj.get("salary_desc") or "")
        city = str(sj.get("city") or "")
        jd_text = str(sj.get("jd_text") or "")
        if existing:
            # 已有本地档案：只补空字段与 BOSS 职位 ID，不覆盖 Must/权重/阈值/JD（用户可能已自定义过）
            payload = {
                "id": existing["id"],
                "boss_job_id": existing.get("boss_job_id") or bj,
                "name": existing.get("name") or name,
                "city": existing.get("city") or city,
                "salary_desc": existing.get("salary_desc") or salary_desc,
                "jd_text": existing.get("jd_text") or jd_text,
                "must": existing.get("must") or {},
                "dimensions": existing.get("dimensions") or default_dimensions_for_kind("general"),
                "thresholds": existing.get("thresholds") or {},
                "short_stint_penalty": existing.get("short_stint_penalty", 10),
                "conflict_penalty": existing.get("conflict_penalty", 15),
                "greeting_template": existing.get("greeting_template") or "",
                "auto_greeting": bool(existing.get("auto_greeting")),
                "source": existing.get("source") or "boss_sync",
            }
            payload["dimensions"] = screener.normalize_weights(payload["dimensions"])
            store.save_job(payload)
            updated += 1
        else:
            # 新同步职位：默认 Must 先放宽（大专+薪资不限误杀少），用户可在职位页 AI 生成或手改
            payload = {
                "id": f"boss_{bj}" if bj else None,
                "boss_job_id": bj,
                "name": name,
                "city": city,
                "salary_desc": salary_desc,
                "jd_text": jd_text,
                "must": {},
                "dimensions": default_dimensions_for_kind("tech" if any(k in name.lower() for k in ("开发", "工程师", "java", "python", "go", "后端", "前端", "测试", "运维")) else "general"),
                "thresholds": {},
                "short_stint_penalty": 10,
                "conflict_penalty": 15,
                "source": "boss_sync",
            }
            # 用 Pydantic 默认 Must 保证完整默认值
            from ...schemas.recruit import MustRule, RecruitThresholds
            payload["must"] = MustRule().dict()
            payload["thresholds"] = RecruitThresholds().dict()
            payload["dimensions"] = screener.normalize_weights(payload["dimensions"])
            store.save_job(payload)
            added += 1
    return {"added": added, "updated": updated, "total": len(synced_jobs or [])}


class BossHrAutomator(BasePlatformAutomator):
    """招聘者浏览器自动化实例：mode = task（筛选任务）/ login（扫码登录）/ manual（批量操作）/ sync_jobs（同步职位）。"""

    PLATFORM = "boss_hr"
    HOME_URL = pages.BOSS_RECRUIT_LOGIN_URL
    RUNNING_MSG = "已进入 BOSS 招聘者环境"

    def __init__(
        self,
        task_id: str,
        name: str,
        job: Optional[dict] = None,
        cfg: Optional[RecruitTaskCreate] = None,
        on_log: Optional[OnLog] = None,
        on_status: Optional[OnStatus] = None,
        mode: str = "task",
        manual_items: Optional[list[dict]] = None,
    ) -> None:
        job = job or {}
        cfg = cfg or RecruitTaskCreate(job_ref=job.get("id") or "temp")

        async def _noop_log(_entry: dict) -> None:
            return None

        async def _noop_status(_status: str, _payload: dict) -> None:
            return None

        super().__init__(
            task_id=task_id,
            name=name,
            sub_tasks=[
                SubTask(
                    filter=JobFilter(keyword=cfg.keywords or job.get("name") or "牛人", city=job.get("city") or None),
                    limit=max(1, int(cfg.round_candidate_limit)),
                )
            ],
            greetings=[],
            interval_seconds=cfg.interval_seconds,
            daily_limit=cfg.max_greets,
            logger=get_logger(f"hr_{task_id}"),
            on_log=on_log or _noop_log,
            on_status=on_status or _noop_status,
            ai_config=cfg.ai_config,
            profile_key=HR_PROFILE_KEY,
        )
        self.job = job
        self.cfg = cfg
        self.mode = mode
        self.manual_items = manual_items or []
        self.manual_results: list[dict] = []
        self.synced_jobs: list[dict] = []
        self.final_state: Optional[str] = None
        self.breaker_reason: str = ""
        self.stats = _default_stats()

    async def _is_logged_in(self) -> bool:
        return await pages.is_recruiter_logged_in(self._page)

    async def _run_loop(self) -> None:
        if self.mode == "login":
            await self._log("SUCCESS", "BOSS 企业招聘者登录成功，账号 Cookie 已保存在独立目录")
            self.final_state = "completed"
            return
        try:
            if self.mode == "sync_jobs":
                assert self._page is not None
                await pages.assert_page_ok(self._page)
                self.synced_jobs = await sync_boss_jobs(self._page, log=self._log)
                await self._log("INFO", f"同步到 {len(self.synced_jobs)} 个 BOSS 在招职位")
                self.final_state = "completed"
                return
            if self.mode == "manual":
                await self._run_manual_batch()
                return
            await self._run_task_pipeline()
        except _StoppedByUser:
            self.final_state = "stopped"
            await self._log("WARN", "任务已被用户手动停止")

    # ── 通用可中断等待 / 暂停闸门 ─────────────────────────────────────────────

    async def _pause_gate(self) -> None:
        if self._pause_event.is_set():
            return
        if self.mode == "task":
            store.update_task(self.task_id, status="paused", last_msg="任务已暂停（可随时恢复或停止）")
            await self._log("INFO", "任务已暂停。点击「继续」恢复执行。")
        while not self._pause_event.is_set():
            if self._stop_event.is_set():
                raise _StoppedByUser()
            await asyncio.sleep(0.5)
        if self.mode == "task" and not self._stop_event.is_set():
            store.update_task(self.task_id, status="running", last_msg="任务已恢复执行")
            await self._log("INFO", "任务继续执行")

    async def _interruptible_sleep(self, seconds: float) -> None:
        end = asyncio.get_event_loop().time() + max(0.1, seconds)
        while asyncio.get_event_loop().time() < end:
            if self._stop_event.is_set():
                raise _StoppedByUser()
            await self._pause_gate()
            await asyncio.sleep(min(0.5, max(0.05, end - asyncio.get_event_loop().time())))

    async def _save_stats(self, last_msg: str = "") -> None:
        payload: dict[str, Any] = {"stats": dict(self.stats)}
        if last_msg:
            payload["last_msg"] = last_msg
        store.update_task(self.task_id, **payload)

    # ── 筛选主流程 ──────────────────────────────────────────────────────────

    async def _run_task_pipeline(self) -> None:
        assert self._page is not None
        page = self._page
        cfg = self.cfg
        job = dict(self.job)

        # 自动触达前必须确认停止闩锁关闭
        latch = actions.read_stop_latch()
        if cfg.exec_mode == "auto_greet" and latch.get("open"):
            raise pages.RiskControlError(f"停止闩锁处于打开状态（{latch.get('reason', '')}），禁止启动自动打招呼任务")

        # 1. 同步在招职位（只读 best-effort），保证候选人关联的 encryptJobId 有对应规则
        try:
            synced = await sync_boss_jobs(page, log=self._log)
            if synced:
                merge_synced_jobs_into_store(synced)
                fresh = store.get_job(cfg.job_ref)
                if fresh:
                    job = fresh
                    self.job = fresh
                await self._log("INFO", f"职位同步完成：共 {len(synced)} 个在招职位（已保留你的自定义筛选规则）")
        except pages.RiskControlError:
            raise
        except Exception as e:
            await self._log("WARN", f"职位同步未成功（不影响本次筛选继续）：{str(e)[:80]}")

        if not job.get("boss_job_id") and cfg.source_mode == "recommend":
            # 推荐模式若未绑定 BOSS 职位，自动尝试按名字匹配刚同步的在招职位
            for j in store.list_jobs():
                if j.get("name") == job.get("name") and j.get("boss_job_id"):
                    job = j
                    self.job = j
                    break
            if not job.get("boss_job_id"):
                await self._log("WARN", "当前职位档案未绑定 BOSS 在招职位 ID，推荐页将使用默认选中职位采集（建议先到「职位与画像」同步并选择对应职位）")

        all_jobs = store.list_jobs()

        # 2. 一次性采全列表到内存（后面读简历会切到聊天页，避免回来列表状态丢失）
        if cfg.source_mode == "search":
            cards_raw = await collect_search(page, job, cfg, log=self._log, should_stop=self._stop_event.is_set)
        elif cfg.source_mode == "greeting":
            cards_raw = await collect_greetings(page, job, cfg, log=self._log, should_stop=self._stop_event.is_set)
        else:
            cards_raw = await collect_recommend(page, job, cfg, log=self._log, should_stop=self._stop_event.is_set)

        cards = dedupe_cards(cards_raw)[: int(cfg.max_list_count)]
        self.stats["list_total"] = len(cards)
        await self._save_stats(f"列表采集完成：去重后 {len(cards)} 人，开始逐人粗筛")
        await self._log("INFO", f"列表采集完成：去重后共 {len(cards)} 人；本轮计划深评上限 {cfg.round_candidate_limit} 人（硬上限每轮粗筛都会全跑）")

        # 先全量落库候选人基础卡片（用户立刻能在候选人库看到这些新牛人）
        card_jobs: dict[str, tuple[dict, str]] = {}  # ck -> (target_job, job_ref)
        for card in cards:
            if cfg.source_mode == "greeting":
                t_job, j_ref, _exact = resolve_job_for_candidate(card, job, all_jobs)
            else:
                t_job, j_ref = job, str(job.get("id") or cfg.job_ref)
            ck = card.get("cand_key") or store.candidate_key(card)
            card["cand_key"] = ck
            card_jobs[ck] = (t_job, j_ref)
            card["job_id"] = t_job.get("boss_job_id") or card.get("job_id") or ""
            store.upsert_candidate(j_ref, card, cfg.source_mode, str(t_job.get("boss_job_id") or ""))

        # 3. 粗筛全量跑（0 模型成本）——硬门槛不过的直接 D 级落库，不进简历阅读队列
        need_deep: list[tuple[dict, dict, str, dict, dict | None, bool]] = []
        for card in cards:
            await self._pause_gate()
            if self._stop_event.is_set():
                raise _StoppedByUser()
            t_job, j_ref = card_jobs[card["cand_key"]]
            ck = card["cand_key"]
            must = t_job.get("must") or {}
            existing = store.get_candidate(j_ref, ck)
            already_c = store.is_already_contacted(j_ref, ck)
            # 新招呼模式候选人主动来找我们：already_contacted 只抑制重复自动回复，不用于粗筛淘汰
            gate_already = False if cfg.source_mode == "greeting" else already_c
            s1 = screener.stage1_gate(
                card,
                must,
                job_salary_max=screener.job_salary_max_k(t_job),
                already_contacted=gate_already,
            )
            if s1["status"] == "reject":
                res = screener.stage1_rejected_result(t_job, s1)
                store.update_candidate(
                    j_ref, ck, stage1=s1, score_result=res, pipeline_status="rejected",
                    last_action="stage1", action_msg="粗筛未通过：" + "；".join(s1.get("reasons") or [])[:180],
                )
                self.stats["stage1_reject"] += 1
                self.stats["tier_counts"]["D"] += 1
                continue

            if s1["status"] == "review":
                self.stats["stage1_review"] += 1
            else:
                self.stats["stage1_pass"] += 1
            # 优先未评过分的新候选人；已评分未触达者（供 auto_greet 补触达）排其次
            has_scored = bool(existing and existing.get("result") and existing.get("score", -1) is not None and existing.get("score", -1) >= 0)
            # 已经触达且本轮目标是发招呼的不再深评（除非新招呼模式还没回复）
            if already_c and not (cfg.source_mode == "greeting" and existing and existing.get("pipeline_status") not in ("contacted", "greet_sent", "resume_requested")):
                continue
            need_deep.append((card, t_job, j_ref, s1, existing, has_scored))

        # 未评过分的排前面（纯规则预估分排序辅助优先级）
        def _prio(item) -> tuple:
            card, t_job, j_ref, s1, existing, has_scored = item
            pre = screener.rule_prescore(t_job, card, s1)["total_score"]
            return (1 if has_scored else 0, -pre)

        need_deep.sort(key=_prio)
        await self._save_stats(f"粗筛完成：通过 {self.stats['stage1_pass']}，人工复核 {self.stats['stage1_review']}，淘汰 {self.stats['stage1_reject']}")
        await self._log(
            "INFO",
            f"粗筛结果：通过 {self.stats['stage1_pass']} 人，待人工复核 {self.stats['stage1_review']} 人，硬门槛淘汰 {self.stats['stage1_reject']} 人（0 模型消耗）",
        )

        queue = need_deep[: int(cfg.round_candidate_limit)]
        auto_greet_halted = False
        consecutive_unknown = 0
        processed_reads = 0

        for idx, (card, t_job, j_ref, s1, existing, has_scored) in enumerate(queue, start=1):
            if self._stop_event.is_set():
                raise _StoppedByUser()
            await self._pause_gate()
            ck = card["cand_key"]
            name = card.get("name") or "候选人"

            # 4. 简历正文读取（先查缓存）
            cached_resume = bool(
                existing
                and existing.get("resume_fetched_at")
                and (existing.get("resume_text") or existing.get("resume_json"))
            )
            resume_json = (existing.get("resume_json") or {}) if cached_resume else {}
            resume_text = (existing.get("resume_text") or "") if cached_resume else ""
            resume_source = (existing.get("resume_source") or "") if cached_resume else ""
            attachment_path = (existing.get("resume_attachment_path") or "") if existing else ""

            if cached_resume:
                self.stats["cache_hit"] += 1
            elif self.stats["resume_new_reads"] >= cfg.max_resume_reads:
                await self._log("WARN", f"已达本次新读简历上限（{cfg.max_resume_reads} 份），{name} 暂保留粗筛/卡片信息待下轮再深评")
                store.update_candidate(
                    j_ref, ck, stage1=s1, pipeline_status="manual_review",
                    action_msg=f"达到本轮新读简历上限 {cfg.max_resume_reads}，暂未打开在线简历",
                )
                continue
            else:
                await self._log("INFO", f"[{idx}/{len(queue)}] 正在读取 {name} 的在线简历（第 {self.stats['resume_new_reads'] + 1}/{cfg.max_resume_reads} 份）…")
                r = await fetch_online_resume(
                    page,
                    card,
                    t_job,
                    download_pdf=False,
                    vision_provider=cfg.vision_provider,
                    vision_model=cfg.vision_model,
                    allow_canvas_vl=True,
                    log=self._log,
                )
                if r.get("rate_limited"):
                    self.breaker_reason = str(r.get("message") or "简历 Canvas 触发平台限流（300×150 占位）")
                    self.final_state = "breaker"
                    await self._save_stats(self.breaker_reason)
                    await self._log("ERROR", f"触发简历读取限流熔断：{self.breaker_reason} 本次任务终止，请勿反复重开，建议冷却 30–60 分钟。")
                    return
                self.stats["resume_new_reads"] += 1
                processed_reads += 1
                if r.get("ok"):
                    resume_json = r.get("resume_json") or {}
                    resume_text = r.get("resume_text") or ""
                    resume_source = r.get("source") or ""
                else:
                    warn = "；".join(r.get("warnings") or [])[:200]
                    await self._log("WARN", f"{name} 在线简历正文未能完整读取（{warn}），将结合卡片摘要与留言进行保守评分")

            # 5. 精评（LLM 证据核验 / 规则预估）
            res: Optional[dict] = None
            if cached_resume and existing and (existing.get("result") or {}).get("scored_by") == "llm":
                res = existing["result"]
                await self._log("INFO", f"{name} 命中简历缓存与历史精评结果，复用评分（节省模型调用）")
            elif cfg.enable_llm_score and (resume_text or len(card.get("full_text") or "") >= 30):
                card["_stage1"] = s1
                greet_txt = str(card.get("greeting_text") or (existing.get("greeting_text") if existing else "") or "")
                try:
                    res = await screener.score_candidate_llm(t_job, card, resume_json, resume_text, cfg.ai_config, greet_txt)
                except Exception as e:
                    await self._log("WARN", f"{name} LLM 精评未成功（{str(e)[:80]}），本次降级为透明规则预估分（结果已标注）")
            if res is None:
                res = screener.rule_prescore(t_job, card, s1, resume_text)

            tier = str(res.get("tier") or "C")
            self.stats["scored"] += 1
            self.stats["tier_counts"][tier] = self.stats["tier_counts"].get(tier, 0) + 1
            pipe_status = "manual_review" if res.get("recommendation") == "review" else ("shortlisted" if tier in ("S", "A") else "scored")
            greet_text_stored = str(card.get("greeting_text") or (existing.get("greeting_text") if existing else "") or "")

            # 6. 自动触达判断（严格：stage1=pass 且非 review 且达分数线且未触达且未超上限）
            do_greet = False
            action_kind = "send_message" if cfg.source_mode == "greeting" else "greet"
            if cfg.exec_mode == "auto_greet":
                if auto_greet_halted:
                    do_greet = False
                elif s1.get("status") != "pass" or res.get("recommendation") == "review":
                    await self._log("INFO", f"{name} 属于粗筛人工复核/非 pass 状态，按安全规则跳过自动打招呼")
                elif res.get("total_score", 0) < cfg.auto_contact_min_score:
                    pass
                elif store.is_already_contacted(j_ref, ck):
                    do_greet = False
                elif self.stats["greets_sent"] >= cfg.max_greets:
                    if not auto_greet_halted:
                        await self._log("INFO", f"本次任务打招呼已达设定上限（{cfg.max_greets}），后续不再自动触达")
                        auto_greet_halted = True
                elif store.get_daily_counter("greet") >= cfg.daily_greet_limit:
                    await self._log("WARN", f"今日累计打招呼已达跨任务日上限（{cfg.daily_greet_limit}），关闭本任务自动触达")
                    auto_greet_halted = True
                else:
                    do_greet = True

            if do_greet:
                opener = await screener.generate_opener(t_job, card, resume_json, cfg.ai_config)
                content_hash = hashlib.sha1(opener.encode("utf-8")).hexdigest()[:10]
                akey = store.make_action_key(action_kind, j_ref, ck, content_hash)
                ok_res, _existing_act = store.reserve_action(akey, j_ref, ck, action_kind, {"text": opener, "source": "auto"})
                if not ok_res:
                    do_greet = False
                else:
                    try:
                        act_res = await (actions.greet_candidate(page, card, t_job, opener, self._log) if action_kind == "greet" else actions.send_message(page, card, opener, self._log))
                        st = act_res.get("status")
                        msg = act_res.get("message", "")
                        if st == "sent":
                            store.finish_action(akey, "sent", msg)
                            self.stats["greets_sent"] += 1
                            store.incr_daily_counter("greet", 1)
                            consecutive_unknown = 0
                            pipe_status = "greet_sent" if action_kind == "greet" else "contacted"
                            await self._log("SUCCESS", f"已向 {name} 自动打招呼：{opener[:50]}")
                        elif st in ("already_contacted", "already_requested", "skipped"):
                            store.finish_action(akey, "skipped", msg)
                            pipe_status = "contacted"
                            consecutive_unknown = 0
                        elif st in ("failed", "not_found"):
                            store.finish_action(akey, "failed", msg)
                            await self._log("WARN", f"{name} 自动打招呼未完成：{msg}")
                            consecutive_unknown = 0
                        else:
                            store.finish_action(akey, "unknown", msg)
                            self.stats["greets_unknown"] += 1
                            store.incr_daily_counter("greet", 1)
                            pipe_status = "contact_unknown"
                            consecutive_unknown += 1
                            await self._log("WARN", f"{name} 打招呼结果未知（请去 BOSS 核实，系统绝不自动重发）：{msg}")
                            if consecutive_unknown >= 2:
                                auto_greet_halted = True
                                await self._log("ERROR", "连续 2 次触达结果无法确认，已熔断本任务的自动打招呼（防页面改版连续错发），后续继续完成评分。")
                    except actions.PlatformQuotaError as e:
                        store.finish_action(akey, "skipped", str(e))
                        auto_greet_halted = True
                        await self._log("WARN", f"平台沟通权益/次数受限，本任务停止自动打招呼：{str(e)[:100]}")
                    except pages.RiskControlError as e:
                        store.finish_action(akey, "failed", str(e))
                        actions.open_stop_latch(str(e), getattr(e, "code", None))
                        self.breaker_reason = f"触发平台风控/安全验证：{str(e)[:200]}"
                        self.final_state = "breaker"
                        await self._save_stats(self.breaker_reason)
                        await self._log("ERROR", self.breaker_reason + " 已打开停止闩锁，后续所有写动作被锁定，请在浏览器完成安全验证并人工确认后清除闩锁。")
                        raise
                    finally:
                        self.stats["actions_done"] += 1

            store.update_candidate(
                j_ref,
                ck,
                greeting_text=greet_text_stored,
                resume_json=resume_json if (resume_json or resume_text) else None,
                resume_text=resume_text if resume_text else None,
                resume_source=resume_source if resume_text else None,
                resume_fetched=bool(resume_text or resume_json),
                resume_attachment_path=attachment_path or None,
                stage1=s1,
                score_result=res,
                pipeline_status=pipe_status,
            )
            await self._save_stats(f"已深评 {idx}/{len(queue)} 人：{name} {res.get('total_score', 0)} 分（{tier} 级）")

            # 7. 节奏控制：候选人间隔 15s+ 抖动；每连续处理 N 人长冷却
            if idx < len(queue):
                if do_greet or cfg.exec_mode == "auto_greet":
                    wait_s = cfg.interval_seconds + random.uniform(0, 6)
                    await self._log("INFO", f"安全节奏：等待 {wait_s:.0f} 秒后继续下一位…")
                else:
                    wait_s = max(3.0, min(8.0, cfg.interval_seconds / 2)) + random.uniform(0, 2)
                await self._interruptible_sleep(wait_s)

            if processed_reads > 0 and processed_reads % cfg.cooldown_every == 0:
                cool_s = cfg.cooldown_minutes * 60
                await self._log("INFO", f"已达连续阅读冷却点（每 {cfg.cooldown_every} 份冷却 {cfg.cooldown_minutes} 分钟），进入冷却倒计时…")
                await self._interruptible_sleep(cool_s)
                await self._log("INFO", "冷却结束，继续执行")

        self.final_state = "completed"
        summary = (
            f"本轮完成：粗筛通过 {self.stats['stage1_pass']} / 复核 {self.stats['stage1_review']} / 淘汰 {self.stats['stage1_reject']}；"
            f"新读简历 {self.stats['resume_new_reads']}（缓存命中 {self.stats['cache_hit']}）；"
            f"精评 {self.stats['scored']} 人（S:{self.stats['tier_counts']['S']} A:{self.stats['tier_counts']['A']} B:{self.stats['tier_counts']['B']}）；"
            f"打招呼 {self.stats['greets_sent']} 成功、{self.stats['greets_unknown']} 待核实"
        )
        await self._log("SUCCESS", summary)
        store.update_task(self.task_id, status="completed", stats=dict(self.stats), last_msg=summary, breaker_reason=self.breaker_reason or "")

    # ── 人工批量动作模式 ─────────────────────────────────────────────────────

    async def _run_manual_batch(self) -> None:
        assert self._page is not None
        page = self._page
        total = len(self.manual_items)
        for i, item in enumerate(self.manual_items, start=1):
            if self._stop_event.is_set():
                break
            await self._pause_gate()
            j_ref = str(item.get("job_ref") or "")
            ck = str(item.get("cand_key") or "")
            action_kind = str(item.get("action") or "")
            force = bool(item.get("force"))
            msg_in = str(item.get("message") or "")

            row = store.get_candidate(j_ref, ck)
            if not row:
                self.manual_results.append({"job_ref": j_ref, "cand_key": ck, "action": action_kind, "status": "failed", "message": "候选人记录不存在"})
                continue

            job = store.get_job(j_ref)
            if not job:
                all_j = store.list_jobs()
                job = next((j for j in all_j if str(j.get("boss_job_id")) == str(row.get("boss_job_id") or "")), None) or {
                    "id": j_ref, "boss_job_id": row.get("boss_job_id") or "", "name": "在招职位", "must": {}, "dimensions": default_dimensions_for_kind("general")
                }

            card = dict(row.get("card") or {})
            for k in ("encrypt_geek_id", "expect_id", "friend_id", "security_id", "name"):
                if row.get(k):
                    card[k] = row[k]
            card["cand_key"] = ck
            card["job_id"] = row.get("boss_job_id") or card.get("job_id") or ""
            card["greeting_text"] = row.get("greeting_text") or card.get("greeting_text") or ""
            card["source_mode"] = row.get("source_mode") or card.get("source_mode") or ""

            # 重评分不需要浏览器写动作，直接本地重算（若开 LLM 则用 AI）
            if action_kind == "rescore":
                st1 = screener.stage1_gate(
                    card, job.get("must") or {}, job_salary_max=screener.job_salary_max_k(job),
                    already_contacted=False if row.get("source_mode") == "greeting" else store.is_already_contacted(j_ref, ck),
                )
                r_text = row.get("resume_text") or ""
                r_json = row.get("resume_json") or {}
                score_res = screener.rule_prescore(job, card, st1, r_text)
                store.update_candidate(j_ref, ck, stage1=st1, score_result=score_res, pipeline_status="scored" if st1.get("passed") else "rejected")
                self.manual_results.append({"job_ref": j_ref, "cand_key": ck, "action": action_kind, "status": "sent", "message": f"已重新粗筛并规则评分：{score_res['total_score']} 分"})
                continue

            # 求简历/发消息走 UI 两阶段前先做幂等预约
            payload_hash = hashlib.sha1((msg_in if action_kind == "send_message" else "").encode("utf-8")).hexdigest()[:10]
            base_key = store.make_action_key(action_kind, j_ref, ck, payload_hash)
            if force:
                akey = f"{base_key}:force:{store.new_action_id()}"
            else:
                akey = base_key

            ok_res, _old = store.reserve_action(akey, j_ref, ck, action_kind, {"text": msg_in[:200]})
            if not ok_res:
                tip = f"已存在历史动作记录（状态 {_old.get('status')}），不重复执行；如已在 BOSS 人工核实需重发请勾选「强制重试」。"
                self.manual_results.append({"job_ref": j_ref, "cand_key": ck, "action": action_kind, "status": "skipped", "message": tip})
                store.update_candidate(j_ref, ck, last_action=action_kind, action_msg=tip)
                continue

            await self._log("INFO", f"[{i}/{total}] 对 {row.get('name')} 执行 {_action_label(action_kind)} …")
            try:
                if action_kind == "greet":
                    opener = await screener.generate_opener(job, card, row.get("resume_json") or {}, self.cfg.ai_config)
                    r = await actions.greet_candidate(page, card, job, opener, self._log)
                elif action_kind == "send_message":
                    text = msg_in or (job.get("greeting_template") or "").replace("{direction}", card.get("expect_position") or "相关领域").replace("{job}", job.get("name") or "在招岗位")
                    r = await actions.send_message(page, card, text, self._log)
                elif action_kind == "request_resume":
                    r = await actions.request_resume(page, card, self._log)
                elif action_kind == "favorite":
                    r = await actions.favorite_safe(page, card, self._log)
                elif action_kind == "download_pdf":
                    r = await actions.download_candidate_attachment(page, card, self._log)
                    if r.get("status") == "sent" and r.get("attachment_path"):
                        store.update_candidate(j_ref, ck, resume_attachment_path=r.get("attachment_path"))
                else:
                    r = {"status": "failed", "message": f"不支持的动作类型：{action_kind}"}

                st = r.get("status") or "unknown"
                db_status = {
                    "sent": "sent",
                    "already_contacted": "skipped",
                    "already_requested": "skipped",
                    "skipped": "skipped",
                    "failed": "failed",
                    "not_found": "failed",
                }.get(st, "unknown")
                store.finish_action(akey, db_status, r.get("message", ""))
                pipe_map = {
                    "greet": "greet_sent" if st == "sent" else (row.get("pipeline_status") or "scored"),
                    "send_message": "contacted" if st == "sent" else (row.get("pipeline_status") or "scored"),
                    "request_resume": "resume_requested" if st == "sent" else (row.get("pipeline_status") or "scored"),
                }
                if st == "unknown":
                    pipe_new = "contact_unknown"
                elif st in ("already_contacted", "already_requested"):
                    pipe_new = "contacted" if action_kind != "request_resume" else "resume_requested"
                else:
                    pipe_new = pipe_map.get(action_kind, row.get("pipeline_status") or "scored")

                if st == "sent" and action_kind in ("greet", "send_message"):
                    store.incr_daily_counter("greet", 1)
                elif st == "unknown" and action_kind in ("greet", "send_message"):
                    store.incr_daily_counter("greet", 1)

                store.update_candidate(j_ref, ck, pipeline_status=pipe_new, last_action=action_kind, action_msg=r.get("message", "")[:300])
                self.manual_results.append({"job_ref": j_ref, "cand_key": ck, "action": action_kind, "status": st, "message": r.get("message", ""), "attachment_path": r.get("attachment_path", "")})
                await self._log("INFO" if st in ("sent", "skipped") else "WARN", f"{row.get('name')}：{r.get('message', '')[:120]}")

            except actions.PlatformQuotaError as e:
                store.finish_action(akey, "failed", str(e))
                self.manual_results.append({"job_ref": j_ref, "cand_key": ck, "action": action_kind, "status": "failed", "message": str(e)})
                await self._log("ERROR", f"平台沟通权益/次数已达上限，停止本批后续触达：{str(e)[:120]}")
                break
            except pages.RiskControlError as e:
                store.finish_action(akey, "unknown", str(e))
                actions.open_stop_latch(str(e), getattr(e, "code", None))
                self.manual_results.append({"job_ref": j_ref, "cand_key": ck, "action": action_kind, "status": "unknown", "message": f"触发平台风控，已锁定停止开关：{str(e)[:150]}"})
                await self._log("ERROR", f"触发风控已停止全部批量写动作并打开停止闩锁：{str(e)[:120]}")
                raise
            except Exception as e:
                store.finish_action(akey, "unknown", str(e))
                self.manual_results.append({"job_ref": j_ref, "cand_key": ck, "action": action_kind, "status": "unknown", "message": f"执行异常（结果未知，请人工核实）：{str(e)[:120]}"})

            if i < total and action_kind in ("greet", "send_message", "request_resume"):
                await self._interruptible_sleep(self.cfg.interval_seconds + random.uniform(0, 6))

        self.final_state = "completed"


def _action_label(action: str) -> str:
    return {
        "greet": "打招呼", "send_message": "发消息", "request_resume": "求简历",
        "favorite": "收藏", "download_pdf": "下载附件简历", "rescore": "重新筛选评分",
    }.get(action, action)
