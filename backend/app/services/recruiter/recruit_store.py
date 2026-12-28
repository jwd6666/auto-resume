"""BOSS 招聘助手本地存储（复用 storage 的 SQLite 库与事务锁）。

候选人简历、姓名、评分证据全部只存本机 SQLite，不上传云端数据库。
写动作通过 hr_actions 表先落 pending 预约（幂等键唯一），崩溃重启后残留 pending
自动转 unknown，绝不自动重发。
"""
from __future__ import annotations

import json
import uuid
from datetime import datetime
from typing import Any, Iterable, Optional

from ..storage import transaction


def now_iso() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def today_str() -> str:
    return datetime.now().strftime("%Y-%m-%d")


def _dumps(v: Any) -> str:
    return json.dumps(v, ensure_ascii=False)


def _loads(raw: Any, default: Any) -> Any:
    if not raw:
        return default
    try:
        return json.loads(raw)
    except Exception:
        return default


def init_recruit_db() -> None:
    with transaction() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS hr_jobs (
                id TEXT PRIMARY KEY,
                boss_job_id TEXT NOT NULL DEFAULT '',
                name TEXT NOT NULL,
                city TEXT NOT NULL DEFAULT '',
                salary_desc TEXT NOT NULL DEFAULT '',
                jd_text TEXT NOT NULL DEFAULT '',
                must_json TEXT NOT NULL,
                dimensions_json TEXT NOT NULL,
                thresholds_json TEXT NOT NULL,
                short_stint_penalty INTEGER NOT NULL DEFAULT 10,
                conflict_penalty INTEGER NOT NULL DEFAULT 15,
                greeting_template TEXT NOT NULL DEFAULT '',
                auto_greeting INTEGER NOT NULL DEFAULT 0,
                source TEXT NOT NULL DEFAULT 'manual',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_hr_jobs_boss_id ON hr_jobs(boss_job_id);

            CREATE TABLE IF NOT EXISTS hr_tasks (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                job_ref TEXT NOT NULL,
                source_mode TEXT NOT NULL,
                config_json TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'idle',
                stats_json TEXT NOT NULL DEFAULT '{}',
                last_msg TEXT NOT NULL DEFAULT '',
                breaker_reason TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS hr_candidates (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                job_ref TEXT NOT NULL,
                boss_job_id TEXT NOT NULL DEFAULT '',
                cand_key TEXT NOT NULL,
                encrypt_geek_id TEXT NOT NULL DEFAULT '',
                expect_id TEXT NOT NULL DEFAULT '',
                friend_id TEXT NOT NULL DEFAULT '',
                security_id TEXT NOT NULL DEFAULT '',
                name TEXT NOT NULL DEFAULT '',
                source_mode TEXT NOT NULL DEFAULT '',
                card_json TEXT NOT NULL DEFAULT '{}',
                greeting_text TEXT NOT NULL DEFAULT '',
                resume_json TEXT NOT NULL DEFAULT '{}',
                resume_text TEXT NOT NULL DEFAULT '',
                resume_source TEXT NOT NULL DEFAULT '',
                resume_fetched_at TEXT NOT NULL DEFAULT '',
                resume_attachment_path TEXT NOT NULL DEFAULT '',
                stage1_json TEXT NOT NULL DEFAULT '{}',
                score INTEGER NOT NULL DEFAULT -1,
                stars INTEGER NOT NULL DEFAULT 0,
                tier TEXT NOT NULL DEFAULT '',
                result_json TEXT NOT NULL DEFAULT '{}',
                pipeline_status TEXT NOT NULL DEFAULT 'new',
                last_action TEXT NOT NULL DEFAULT '',
                action_msg TEXT NOT NULL DEFAULT '',
                first_seen_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                UNIQUE(job_ref, cand_key)
            );
            CREATE INDEX IF NOT EXISTS idx_hr_cand_job_score ON hr_candidates(job_ref, score);
            CREATE INDEX IF NOT EXISTS idx_hr_cand_job_tier ON hr_candidates(job_ref, tier);
            CREATE INDEX IF NOT EXISTS idx_hr_cand_job_status ON hr_candidates(job_ref, pipeline_status);

            CREATE TABLE IF NOT EXISTS hr_actions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                action_key TEXT NOT NULL UNIQUE,
                job_ref TEXT NOT NULL,
                cand_key TEXT NOT NULL,
                action_type TEXT NOT NULL,
                payload_json TEXT NOT NULL DEFAULT '{}',
                status TEXT NOT NULL,
                result_msg TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_hr_actions_cand ON hr_actions(job_ref, cand_key);

            CREATE TABLE IF NOT EXISTS hr_kv (
                k TEXT PRIMARY KEY,
                v TEXT NOT NULL
            );
            """
        )
        # 崩溃恢复：上次未闭环的 pending 写动作一律转为 unknown（结果未知），禁止自动重发
        conn.execute(
            "UPDATE hr_actions SET status='unknown', result_msg=?, updated_at=? WHERE status='pending'",
            ("进程中断，动作已预约但结果未确认；请先在 BOSS 会话核实", now_iso()),
        )


# ── KV 与持久化计数（搜索限流 / 每日打招呼上限 / 熔断闩锁） ─────────────────────


def kv_get(key: str, default: str = "") -> str:
    with transaction() as conn:
        row = conn.execute("SELECT v FROM hr_kv WHERE k=?", (key,)).fetchone()
        return str(row["v"]) if row else default


def kv_set(key: str, value: str) -> None:
    with transaction() as conn:
        conn.execute(
            "INSERT INTO hr_kv(k,v) VALUES(?,?) ON CONFLICT(k) DO UPDATE SET v=excluded.v",
            (key, value),
        )


def kv_get_json(key: str, default: Any = None) -> Any:
    raw = kv_get(key, "")
    return _loads(raw, default)


def kv_set_json(key: str, value: Any) -> None:
    kv_set(key, _dumps(value))


def get_daily_counter(prefix: str) -> int:
    raw = kv_get(f"daily:{prefix}:{today_str()}", "0")
    try:
        return int(raw or 0)
    except ValueError:
        return 0


def incr_daily_counter(prefix: str, delta: int = 1) -> int:
    with transaction() as conn:
        k = f"daily:{prefix}:{today_str()}"
        row = conn.execute("SELECT v FROM hr_kv WHERE k=?", (k,)).fetchone()
        try:
            cur = int(row["v"]) if row else 0
        except (ValueError, TypeError):
            cur = 0
        nxt = cur + delta
        conn.execute(
            "INSERT INTO hr_kv(k,v) VALUES(?,?) ON CONFLICT(k) DO UPDATE SET v=excluded.v",
            (k, str(nxt)),
        )
        return nxt


# ── 职位档案（人才画像） CRUD ────────────────────────────────────────────────


def _job_row_to_dict(row) -> dict:
    d = dict(row)
    return {
        "id": d["id"],
        "boss_job_id": d["boss_job_id"],
        "name": d["name"],
        "city": d["city"],
        "salary_desc": d["salary_desc"],
        "jd_text": d["jd_text"],
        "must": _loads(d["must_json"], {}),
        "dimensions": _loads(d["dimensions_json"], []),
        "thresholds": _loads(d["thresholds_json"], {}),
        "short_stint_penalty": d["short_stint_penalty"],
        "conflict_penalty": d["conflict_penalty"],
        "greeting_template": d["greeting_template"],
        "auto_greeting": bool(d["auto_greeting"]),
        "source": d["source"],
        "created_at": d["created_at"],
        "updated_at": d["updated_at"],
    }


def save_job(job_dict: dict) -> dict:
    jid = job_dict["id"]
    ts = now_iso()
    with transaction() as conn:
        old = conn.execute("SELECT created_at FROM hr_jobs WHERE id=?", (jid,)).fetchone()
        created = old["created_at"] if old else ts
        conn.execute(
            """INSERT INTO hr_jobs(
                id,boss_job_id,name,city,salary_desc,jd_text,must_json,dimensions_json,thresholds_json,
                short_stint_penalty,conflict_penalty,greeting_template,auto_greeting,source,created_at,updated_at
            ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            ON CONFLICT(id) DO UPDATE SET
                boss_job_id=excluded.boss_job_id, name=excluded.name, city=excluded.city,
                salary_desc=excluded.salary_desc, jd_text=excluded.jd_text, must_json=excluded.must_json,
                dimensions_json=excluded.dimensions_json, thresholds_json=excluded.thresholds_json,
                short_stint_penalty=excluded.short_stint_penalty, conflict_penalty=excluded.conflict_penalty,
                greeting_template=excluded.greeting_template, auto_greeting=excluded.auto_greeting,
                source=excluded.source, updated_at=excluded.updated_at""",
            (
                jid,
                job_dict.get("boss_job_id", ""),
                job_dict.get("name", ""),
                job_dict.get("city", ""),
                job_dict.get("salary_desc", ""),
                job_dict.get("jd_text", ""),
                _dumps(job_dict.get("must") or {}),
                _dumps(job_dict.get("dimensions") or []),
                _dumps(job_dict.get("thresholds") or {}),
                int(job_dict.get("short_stint_penalty", 10)),
                int(job_dict.get("conflict_penalty", 15)),
                job_dict.get("greeting_template", ""),
                1 if job_dict.get("auto_greeting") else 0,
                job_dict.get("source", "manual"),
                created,
                ts,
            ),
        )
    return get_job(jid)  # type: ignore[return-value]


def get_job(job_id: str) -> Optional[dict]:
    with transaction() as conn:
        row = conn.execute("SELECT * FROM hr_jobs WHERE id=?", (job_id,)).fetchone()
    return _job_row_to_dict(row) if row else None


def get_job_by_boss_id(boss_job_id: str) -> Optional[dict]:
    if not boss_job_id:
        return None
    with transaction() as conn:
        row = conn.execute(
            "SELECT * FROM hr_jobs WHERE boss_job_id=? ORDER BY updated_at DESC LIMIT 1",
            (boss_job_id,),
        ).fetchone()
    return _job_row_to_dict(row) if row else None


def list_jobs() -> list[dict]:
    with transaction() as conn:
        rows = conn.execute("SELECT * FROM hr_jobs ORDER BY updated_at DESC").fetchall()
    return [_job_row_to_dict(r) for r in rows]


def delete_job(job_id: str) -> bool:
    with transaction() as conn:
        cur = conn.execute("DELETE FROM hr_jobs WHERE id=?", (job_id,))
        return cur.rowcount > 0


# ── HR 任务持久化 ────────────────────────────────────────────────────────────


def _task_row_to_dict(row) -> dict:
    d = dict(row)
    return {
        "id": d["id"],
        "name": d["name"],
        "job_ref": d["job_ref"],
        "source_mode": d["source_mode"],
        "config": _loads(d["config_json"], {}),
        "status": d["status"],
        "stats": _loads(d["stats_json"], {}),
        "last_msg": d["last_msg"],
        "breaker_reason": d["breaker_reason"],
        "created_at": d["created_at"],
        "updated_at": d["updated_at"],
    }


def create_task(task_id: str, name: str, job_ref: str, source_mode: str, config: dict) -> dict:
    ts = now_iso()
    stats = {
        "list_total": 0,
        "stage1_pass": 0,
        "stage1_review": 0,
        "stage1_reject": 0,
        "scored": 0,
        "cache_hit": 0,
        "resume_new_reads": 0,
        "greets_sent": 0,
        "greets_unknown": 0,
        "tier_counts": {"S": 0, "A": 0, "B": 0, "C": 0, "D": 0},
    }
    with transaction() as conn:
        conn.execute(
            """INSERT INTO hr_tasks(id,name,job_ref,source_mode,config_json,status,stats_json,last_msg,created_at,updated_at)
               VALUES(?,?,?,?,?,?,?,?,?,?)""",
            (task_id, name, job_ref, source_mode, _dumps(config), "idle", _dumps(stats), "任务已创建", ts, ts),
        )
    return get_task(task_id)  # type: ignore[return-value]


def update_task(
    task_id: str,
    *,
    status: Optional[str] = None,
    stats: Optional[dict] = None,
    last_msg: Optional[str] = None,
    breaker_reason: Optional[str] = None,
) -> None:
    sets: list[str] = ["updated_at=?"]
    args: list[Any] = [now_iso()]
    if status is not None:
        sets.append("status=?")
        args.append(status)
    if stats is not None:
        sets.append("stats_json=?")
        args.append(_dumps(stats))
    if last_msg is not None:
        sets.append("last_msg=?")
        args.append(last_msg)
    if breaker_reason is not None:
        sets.append("breaker_reason=?")
        args.append(breaker_reason)
    args.append(task_id)
    with transaction() as conn:
        conn.execute(f"UPDATE hr_tasks SET {', '.join(sets)} WHERE id=?", args)


def get_task(task_id: str) -> Optional[dict]:
    with transaction() as conn:
        row = conn.execute("SELECT * FROM hr_tasks WHERE id=?", (task_id,)).fetchone()
    return _task_row_to_dict(row) if row else None


def list_tasks(limit: int = 50) -> list[dict]:
    with transaction() as conn:
        rows = conn.execute("SELECT * FROM hr_tasks ORDER BY created_at DESC LIMIT ?", (int(limit),)).fetchall()
    return [_task_row_to_dict(r) for r in rows]


# ── 候选人库 CRUD 与去重 ──────────────────────────────────────────────────────


def candidate_key(card: dict) -> str:
    """候选人稳定去重键：优先 encryptGeekId，其次 expectId，再次 friendId，最后内容哈希。"""
    geek = str(card.get("encrypt_geek_id") or card.get("encryptGeekId") or "").strip()
    if geek:
        return f"g:{geek}"
    exp = str(card.get("expect_id") or card.get("expectId") or "").strip()
    if exp:
        return f"e:{exp}"
    fid = str(card.get("friend_id") or card.get("friendId") or "").strip()
    if fid:
        return f"f:{fid}"
    import hashlib

    raw = f"{card.get('name', '')}|{card.get('experience_text', '')}|{card.get('company', '')}|{card.get('school', '')}"
    return "h:" + hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]


def upsert_candidate(job_ref: str, card: dict, source_mode: str, boss_job_id: str = "") -> tuple[str, bool]:
    """写入/合并候选人卡片信息。已存在时只补空字段并更新活跃/状态信息，不清空已有评分与简历缓存。

    返回 (cand_key, is_new)。
    """
    ck = candidate_key(card)
    ts = now_iso()
    with transaction() as conn:
        row = conn.execute(
            "SELECT * FROM hr_candidates WHERE job_ref=? AND cand_key=?",
            (job_ref, ck),
        ).fetchone()
        if row is None:
            conn.execute(
                """INSERT INTO hr_candidates(
                    job_ref,boss_job_id,cand_key,encrypt_geek_id,expect_id,friend_id,security_id,name,
                    source_mode,card_json,greeting_text,first_seen_at,updated_at
                ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    job_ref,
                    boss_job_id or str(card.get("job_id") or ""),
                    ck,
                    str(card.get("encrypt_geek_id") or ""),
                    str(card.get("expect_id") or ""),
                    str(card.get("friend_id") or ""),
                    str(card.get("security_id") or ""),
                    str(card.get("name") or ""),
                    source_mode,
                    _dumps(card),
                    str(card.get("greeting_text") or ""),
                    ts,
                    ts,
                ),
            )
            return ck, True

        old_card = _loads(row["card_json"], {})
        merged = dict(old_card)
        for k, v in card.items():
            if v not in (None, "", [], {}):
                merged[k] = v
        greeting = row["greeting_text"] or str(merged.get("greeting_text") or "")
        conn.execute(
            """UPDATE hr_candidates SET
                boss_job_id=CASE WHEN ?!='' THEN ? ELSE boss_job_id END,
                encrypt_geek_id=CASE WHEN ?!='' THEN ? ELSE encrypt_geek_id END,
                expect_id=CASE WHEN ?!='' THEN ? ELSE expect_id END,
                friend_id=CASE WHEN ?!='' THEN ? ELSE friend_id END,
                security_id=CASE WHEN ?!='' THEN ? ELSE security_id END,
                name=CASE WHEN ?!='' THEN ? ELSE name END,
                card_json=?, greeting_text=?, updated_at=?
               WHERE job_ref=? AND cand_key=?""",
            (
                boss_job_id or str(card.get("job_id") or ""),
                boss_job_id or str(card.get("job_id") or ""),
                str(card.get("encrypt_geek_id") or ""),
                str(card.get("encrypt_geek_id") or ""),
                str(card.get("expect_id") or ""),
                str(card.get("expect_id") or ""),
                str(card.get("friend_id") or ""),
                str(card.get("friend_id") or ""),
                str(card.get("security_id") or ""),
                str(card.get("security_id") or ""),
                str(card.get("name") or ""),
                str(card.get("name") or ""),
                _dumps(merged),
                greeting,
                ts,
                job_ref,
                ck,
            ),
        )
        return ck, False


def _cand_row_to_dict(row) -> dict:
    d = dict(row)
    out = {
        "id": d["id"],
        "job_ref": d["job_ref"],
        "boss_job_id": d["boss_job_id"],
        "cand_key": d["cand_key"],
        "encrypt_geek_id": d["encrypt_geek_id"],
        "expect_id": d["expect_id"],
        "friend_id": d["friend_id"],
        "security_id": d["security_id"],
        "name": d["name"],
        "source_mode": d["source_mode"],
        "card": _loads(d["card_json"], {}),
        "greeting_text": d["greeting_text"],
        "resume_json": _loads(d["resume_json"], {}),
        "resume_text": d["resume_text"],
        "resume_source": d["resume_source"],
        "resume_fetched_at": d["resume_fetched_at"],
        "resume_attachment_path": d["resume_attachment_path"],
        "stage1": _loads(d["stage1_json"], {}),
        "score": d["score"],
        "stars": d["stars"],
        "tier": d["tier"],
        "result": _loads(d["result_json"], {}),
        "pipeline_status": d["pipeline_status"],
        "last_action": d["last_action"],
        "action_msg": d["action_msg"],
        "first_seen_at": d["first_seen_at"],
        "updated_at": d["updated_at"],
    }
    # 展开常用卡片字段到顶层，前端表格无需层层解 card_json
    c = out["card"] or {}
    for k in ("degree", "salary", "experience_text", "expect_position", "expect_city", "job_status", "skills", "company", "title", "full_text"):
        if out.get(k) in (None, ""):
            out[k] = c.get(k)
    return out


def get_candidate(job_ref: str, cand_key: str) -> Optional[dict]:
    with transaction() as conn:
        row = conn.execute(
            "SELECT * FROM hr_candidates WHERE job_ref=? AND cand_key=?",
            (job_ref, cand_key),
        ).fetchone()
    return _cand_row_to_dict(row) if row else None


def find_candidate_any_job(cand_key: str) -> Optional[dict]:
    with transaction() as conn:
        row = conn.execute(
            "SELECT * FROM hr_candidates WHERE cand_key=? ORDER BY updated_at DESC LIMIT 1",
            (cand_key,),
        ).fetchone()
    return _cand_row_to_dict(row) if row else None


def get_candidates_by_keys(keys: Iterable[str]) -> list[dict]:
    keys = [k for k in keys]
    if not keys:
        return []
    out: list[dict] = []
    with transaction() as conn:
        for i in range(0, len(keys), 500):
            chunk = keys[i : i + 500]
            ph = ",".join("?" for _ in chunk)
            rows = conn.execute(f"SELECT * FROM hr_candidates WHERE cand_key IN ({ph})", chunk).fetchall()
            out.extend(_cand_row_to_dict(r) for r in rows)
    return out


def update_candidate(
    job_ref: str,
    cand_key: str,
    *,
    greeting_text: Optional[str] = None,
    resume_json: Optional[dict] = None,
    resume_text: Optional[str] = None,
    resume_source: Optional[str] = None,
    resume_fetched: bool = False,
    resume_attachment_path: Optional[str] = None,
    stage1: Optional[dict] = None,
    score_result: Optional[dict] = None,
    pipeline_status: Optional[str] = None,
    last_action: Optional[str] = None,
    action_msg: Optional[str] = None,
) -> None:
    sets: list[str] = ["updated_at=?"]
    args: list[Any] = [now_iso()]
    if greeting_text is not None:
        sets += ["greeting_text=?"]
        args.append(greeting_text)
    if resume_json is not None:
        sets += ["resume_json=?"]
        args.append(_dumps(resume_json))
    if resume_text is not None:
        sets += ["resume_text=?"]
        args.append(resume_text)
    if resume_source is not None:
        sets += ["resume_source=?"]
        args.append(resume_source)
    if resume_fetched:
        sets += ["resume_fetched_at=?"]
        args.append(now_iso())
    if resume_attachment_path is not None:
        sets += ["resume_attachment_path=?"]
        args.append(resume_attachment_path)
    if stage1 is not None:
        sets += ["stage1_json=?"]
        args.append(_dumps(stage1))
    if score_result is not None:
        sets += [
            "score=?", "stars=?", "tier=?", "result_json=?",
        ]
        args += [
            int(score_result.get("total_score", 0)),
            int(score_result.get("stars", 0)),
            str(score_result.get("tier", "")),
            _dumps(score_result),
        ]
    if pipeline_status is not None:
        sets += ["pipeline_status=?"]
        args.append(pipeline_status)
    if last_action is not None:
        sets += ["last_action=?"]
        args.append(last_action)
    if action_msg is not None:
        sets += ["action_msg=?"]
        args.append(action_msg)
    args += [job_ref, cand_key]
    with transaction() as conn:
        conn.execute(f"UPDATE hr_candidates SET {', '.join(sets)} WHERE job_ref=? AND cand_key=?", args)


def is_already_contacted(job_ref: str, cand_key: str) -> bool:
    """同职位下已经打过招呼/发过消息/求过简历则视为已触达（按候选人 ID + 职位去重）。"""
    with transaction() as conn:
        row = conn.execute(
            "SELECT pipeline_status FROM hr_candidates WHERE job_ref=? AND cand_key=?",
            (job_ref, cand_key),
        ).fetchone()
        if row and row["pipeline_status"] in ("contacted", "greet_sent", "resume_requested", "resume_received"):
            return True
        act = conn.execute(
            """SELECT 1 FROM hr_actions WHERE job_ref=? AND cand_key=?
               AND action_type IN ('greet','send_message','request_resume') AND status IN ('pending','sent','confirmed')
               LIMIT 1""",
            (job_ref, cand_key),
        ).fetchone()
        return act is not None


def list_candidates(
    *,
    job_ref: str = "",
    tier: str = "",
    pipeline_status: str = "",
    source_mode: str = "",
    keyword: str = "",
    min_score: int = -1,
    page: int = 1,
    page_size: int = 50,
    sort_by: str = "score",
) -> dict:
    where: list[str] = []
    args: list[Any] = []
    if job_ref:
        where.append("job_ref=?")
        args.append(job_ref)
    if tier:
        where.append("tier=?")
        args.append(tier)
    if pipeline_status:
        where.append("pipeline_status=?")
        args.append(pipeline_status)
    if source_mode:
        where.append("source_mode=?")
        args.append(source_mode)
    if min_score >= 0:
        where.append("score>=?")
        args.append(min_score)
    if keyword.strip():
        where.append("(name LIKE ? OR greeting_text LIKE ? OR resume_text LIKE ?)")
        kw = f"%{keyword.strip()}%"
        args += [kw, kw, kw]
    clause = ("WHERE " + " AND ".join(where)) if where else ""
    order = {
        "score": "CASE WHEN score < 0 THEN 1 ELSE 0 END, score DESC, updated_at DESC",
        "newest": "updated_at DESC",
        "oldest": "first_seen_at ASC",
    }.get(sort_by, "CASE WHEN score < 0 THEN 1 ELSE 0 END, score DESC, updated_at DESC")
    page = max(1, int(page))
    page_size = max(1, min(200, int(page_size)))
    with transaction() as conn:
        total = conn.execute(f"SELECT COUNT(*) AS c FROM hr_candidates {clause}", args).fetchone()["c"]
        rows = conn.execute(
            f"SELECT * FROM hr_candidates {clause} ORDER BY {order} LIMIT ? OFFSET ?",
            args + [page_size, (page - 1) * page_size],
        ).fetchall()
    return {
        "total": total,
        "page": page,
        "page_size": page_size,
        "items": [_cand_row_to_dict(r) for r in rows],
    }


def stats_overview(job_ref: str = "") -> dict:
    clause = "WHERE job_ref=?" if job_ref else ""
    args = [job_ref] if job_ref else []
    today_start = datetime.now().strftime("%Y-%m-%d") + " 00:00:00"
    with transaction() as conn:
        total = conn.execute(f"SELECT COUNT(*) AS c FROM hr_candidates {clause}", args).fetchone()["c"]
        tiers = {r["tier"]: r["c"] for r in conn.execute(
            f"SELECT tier, COUNT(*) AS c FROM hr_candidates {clause} GROUP BY tier", args
        ).fetchall()}
        stages = {r["pipeline_status"]: r["c"] for r in conn.execute(
            f"SELECT pipeline_status, COUNT(*) AS c FROM hr_candidates {clause} GROUP BY pipeline_status", args
        ).fetchall()}
        today_new = conn.execute(
            f"SELECT COUNT(*) AS c FROM hr_candidates {clause} {'AND' if clause else 'WHERE'} first_seen_at >= ?",
            args + [today_start],
        ).fetchone()["c"]
    return {
        "total": total,
        "today_new": today_new,
        "tiers": {k: tiers.get(k, 0) for k in ("S", "A", "B", "C", "D")},
        "pipeline": stages,
        "greeted_total": sum(stages.get(k, 0) for k in ("contacted", "greet_sent", "resume_requested", "resume_received")),
        "resume_received_total": stages.get("resume_received", 0),
        "resume_cached_total": sum(stages.get(k, 0) for k in ("scored", "manual_review", "shortlisted", "contacted", "greet_sent", "resume_requested", "resume_received", "rejected")),
    }


# ── 写动作幂等预约（先落 pending，再执行；结果未知绝不自动重发） ─────────────────


def reserve_action(action_key: str, job_ref: str, cand_key: str, action_type: str, payload: Optional[dict] = None) -> tuple[bool, dict]:
    """原子预约动作。

    返回 (can_execute, row_dict)：
    - 首次插入 pending 返回 (True, row)；
    - 已存在 confirmed/sent/pending 返回 (False, 已有记录)，调用方不得重复执行；
    - 已存在 failed/unknown 也返回 (False, 已有记录)，必须由人工核实后走 force 显式重试（新建 attempt key）。
    """
    ts = now_iso()
    with transaction() as conn:
        row = conn.execute("SELECT * FROM hr_actions WHERE action_key=?", (action_key,)).fetchone()
        if row is not None:
            return False, _action_row_to_dict(row)
        conn.execute(
            """INSERT INTO hr_actions(action_key,job_ref,cand_key,action_type,payload_json,status,created_at,updated_at)
               VALUES(?,?,?,?,?,?,?,?)""",
            (action_key, job_ref, cand_key, action_type, _dumps(payload or {}), "pending", ts, ts),
        )
        row = conn.execute("SELECT * FROM hr_actions WHERE action_key=?", (action_key,)).fetchone()
        return True, _action_row_to_dict(row)


def finish_action(action_key: str, status: str, message: str = "") -> None:
    if status not in ("pending", "sent", "confirmed", "failed", "unknown", "skipped"):
        raise ValueError(f"非法动作状态: {status}")
    with transaction() as conn:
        conn.execute(
            "UPDATE hr_actions SET status=?, result_msg=?, updated_at=? WHERE action_key=?",
            (status, message[:1000], now_iso(), action_key),
        )


def get_action(action_key: str) -> Optional[dict]:
    with transaction() as conn:
        row = conn.execute("SELECT * FROM hr_actions WHERE action_key=?", (action_key,)).fetchone()
    return _action_row_to_dict(row) if row else None


def list_actions(job_ref: str = "", cand_key: str = "", limit: int = 50) -> list[dict]:
    where: list[str] = []
    args: list[Any] = []
    if job_ref:
        where.append("job_ref=?")
        args.append(job_ref)
    if cand_key:
        where.append("cand_key=?")
        args.append(cand_key)
    clause = ("WHERE " + " AND ".join(where)) if where else ""
    with transaction() as conn:
        rows = conn.execute(
            f"SELECT * FROM hr_actions {clause} ORDER BY id DESC LIMIT ?", args + [int(limit)]
        ).fetchall()
    return [_action_row_to_dict(r) for r in rows]


def _action_row_to_dict(row) -> dict:
    d = dict(row)
    return {
        "action_key": d["action_key"],
        "job_ref": d["job_ref"],
        "cand_key": d["cand_key"],
        "action_type": d["action_type"],
        "payload": _loads(d["payload_json"], {}),
        "status": d["status"],
        "result_msg": d["result_msg"],
        "created_at": d["created_at"],
        "updated_at": d["updated_at"],
    }


def make_action_key(action_type: str, job_ref: str, cand_key: str, content_hash: str = "") -> str:
    return f"{action_type}:{job_ref}:{cand_key}:{content_hash}"


def new_action_id() -> str:
    return uuid.uuid4().hex[:12]
