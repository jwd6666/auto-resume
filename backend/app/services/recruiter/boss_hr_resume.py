"""BOSS 在线简历三级读取：官方查看器 JSON → 侧栏与附件 PDF → Canvas 多模态兜底。

参考实现与踩坑结论（均在代码内注明出处）：
1. 完整在线简历由官方页面请求 /wapi/zpjob/view/geek/info/v2（带 wasm challenge），不能伪造 challenge；
   正确做法是让官方页面 window.top.iBossRoot.resume.newChatResumeViewer 打开，再：
   - 监听该请求的响应 JSON（核对响应 URL 的 uid / securityId 与目标一致）；
   - 或从弹窗内部 Vue 实例 resumeInfo 读取（核对弹窗绑定的 securityId 防读到上一位候选人）。
   （机制参考 can4hou6joeng4/boss-agent-cli _ONLINE_RESUME_JS，MIT License。）
2. 旧只读接口 /wapi/zpjob/view/geek/info 参数为 uid + encryptJid + securityId，
   若返回「旧简历接口已下线」则回退官方查看器。
3. Canvas（WASM 绘制）兜底：300x150 是未渲染占位（后台节流或平台限流），置前重试一次仍失败
   立即返回 rate_limited=True 交上层冷却熔断，绝不反复重开延长冷却；弹窗关闭用自带关闭按钮，不乱按 Esc。
   （参考 boss-recruit-kit platform-notes.md 踩坑记录，见其 LICENSE MIT 正文及附加使用说明。）
"""
from __future__ import annotations

import asyncio
import base64
import json
import re
from pathlib import Path
from typing import Any, Awaitable, Callable, Optional
from urllib.parse import parse_qs, unquote, urljoin, urlsplit

from patchright.async_api import Page

from app.core.config import DATA_DIR
from ..resume_parser import _pypdf_extract
from . import boss_hr_pages as pages
from .boss_hr_collector import page_xhr_json
from .screener import _extract_json_obj

LogFn = Optional[Callable[[str, str], Awaitable[None]]]

BASE_FIELDS = ["name", "gender", "ageDesc", "degreeCategory", "workYearDesc", "activeTimeDesc", "large"]
DETAIL_KEYS = [
    "geekBaseInfo", "showExpectPosition", "geekWorkExpList", "geekProjExpList",
    "geekEduExpList", "jobCompetitive", "geekCertificationList",
]


def _hr_resume_dir() -> Path:
    d = DATA_DIR / "hr_resumes"
    d.mkdir(parents=True, exist_ok=True)
    return d


def is_usable_geek_detail(info: Any) -> bool:
    """geekDetailInfo 是否有真实简历正文（非空壳且未隐藏简历）。"""
    if not isinstance(info, dict) or info.get("hiddenResume") is True:
        return False
    base = info.get("geekBaseInfo")
    if isinstance(base, dict) and any(base.get(k) for k in ("name", "ageDesc", "degreeCategory", "workYearDesc")):
        return True
    return any(isinstance(info.get(k), list) and info.get(k) for k in ("geekWorkExpList", "geekEduExpList", "geekProjExpList"))


def extract_geek_detail_from_response(payload: dict) -> dict:
    """从接口响应或已解包对象里取 geekDetailInfo（兼容空 zpData 回退 data）。"""
    if not isinstance(payload, dict):
        return {}
    if isinstance(payload.get("geekDetailInfo"), dict):
        return payload["geekDetailInfo"]
    for key in ("zpData", "data"):
        cont = payload.get(key)
        if isinstance(cont, dict) and isinstance(cont.get("geekDetailInfo"), dict):
            return cont["geekDetailInfo"]
    return {}


def geek_detail_to_resume(info: dict) -> dict:
    """把 geekDetailInfo 映射为结构化简历字段（供两段式评分与抽屉展示）。"""
    info = info or {}
    b = info.get("geekBaseInfo") if isinstance(info.get("geekBaseInfo"), dict) else {}
    exp = info.get("showExpectPosition") if isinstance(info.get("showExpectPosition"), dict) else {}

    works = []
    for w in info.get("geekWorkExpList") or []:
        if not isinstance(w, dict):
            continue
        works.append({
            "company": str(w.get("company") or w.get("companyName") or ""),
            "position": str(w.get("positionName") or w.get("position") or w.get("jobName") or ""),
            "start": str(w.get("startYearMonStr") or w.get("startDate") or ""),
            "end": str(w.get("endYearMonStr") or w.get("endDate") or ""),
            "duration": str(w.get("workYearDesc") or w.get("duration") or ""),
            "responsibility": str(w.get("responsibility") or w.get("content") or w.get("workContent") or ""),
            "performance": str(w.get("workPerformance") or w.get("performance") or w.get("achievement") or ""),
        })

    projs = []
    for p in info.get("geekProjExpList") or []:
        if not isinstance(p, dict):
            continue
        projs.append({
            "name": str(p.get("name") or p.get("projectName") or ""),
            "role": str(p.get("roleName") or p.get("role") or ""),
            "start": str(p.get("startYearMonStr") or p.get("startDate") or ""),
            "end": str(p.get("endYearMonStr") or p.get("endDate") or ""),
            "description": str(p.get("projectDescription") or p.get("description") or p.get("content") or ""),
            "performance": str(p.get("performance") or p.get("projectPerformance") or ""),
        })

    edus = []
    for e in info.get("geekEduExpList") or []:
        if not isinstance(e, dict):
            continue
        edus.append({
            "school": str(e.get("school") or e.get("schoolName") or ""),
            "major": str(e.get("major") or e.get("majorName") or ""),
            "degree": str(e.get("degreeName") or e.get("degreeDesc") or e.get("degree") or ""),
            "start": str(e.get("startYearMonStr") or e.get("startDate") or ""),
            "end": str(e.get("endYearMonStr") or e.get("endDate") or ""),
        })

    certs = []
    for c in info.get("geekCertificationList") or []:
        if isinstance(c, dict) and isinstance(c.get("certName"), str) and c["certName"].strip():
            certs.append(c["certName"].strip())
        elif isinstance(c, str) and c.strip():
            certs.append(c.strip())

    advantage = str(info.get("advantage") or info.get("geekAdvantage") or b.get("advantage") or "").strip()
    return {
        "basic": {
            "name": str(b.get("name") or ""),
            "age": str(b.get("ageDesc") or ""),
            "degree": str(b.get("degreeCategory") or ""),
            "work_years": str(b.get("workYearDesc") or ""),
            "active": str(b.get("activeTimeDesc") or ""),
        },
        "expectation": {
            "position": str(exp.get("positionName") or exp.get("expectPositionName") or exp.get("position") or ""),
            "salary": str(exp.get("salaryDesc") or exp.get("salary") or ""),
            "city": str(exp.get("locationName") or exp.get("cityName") or exp.get("expectCity") or ""),
        },
        "advantage": advantage,
        "work_experience": works,
        "project_experience": projs,
        "education": edus,
        "certifications": certs,
    }


def resume_to_text(r: dict) -> str:
    """把结构化简历排版为纯文本。"""
    b = r.get("basic") or {}
    e = r.get("expectation") or {}
    lines = [
        f"姓名：{b.get('name', '')}  年龄：{b.get('age', '')}  学历：{b.get('degree', '')}  工作年限：{b.get('work_years', '')}  状态：{b.get('active', '')}",
        f"期望职位：{e.get('position', '')}  期望薪资：{e.get('salary', '')}  期望城市：{e.get('city', '')}",
    ]
    if r.get("advantage"):
        lines += ["", "【个人优势】", str(r["advantage"])]
    if r.get("work_experience"):
        lines += ["", "【工作经历】"]
        for i, w in enumerate(r["work_experience"], 1):
            lines.append(f"{i}. {w.get('company', '')} | {w.get('position', '')} | {w.get('start', '')} - {w.get('end', '') or '至今'} {w.get('duration', '')}")
            if w.get("responsibility"):
                lines.append(f"   职责内容：{w['responsibility']}")
            if w.get("performance"):
                lines.append(f"   工作业绩：{w['performance']}")
    if r.get("project_experience"):
        lines += ["", "【项目经历】"]
        for i, p in enumerate(r["project_experience"], 1):
            lines.append(f"{i}. {p.get('name', '')} | {p.get('role', '')} | {p.get('start', '')} - {p.get('end', '')}")
            if p.get("description"):
                lines.append(f"   项目描述：{p['description']}")
            if p.get("performance"):
                lines.append(f"   项目业绩：{p['performance']}")
    if r.get("education"):
        lines += ["", "【教育经历】"]
        for i, edu in enumerate(r["education"], 1):
            lines.append(f"{i}. {edu.get('school', '')} | {edu.get('major', '')} | {edu.get('degree', '')} | {edu.get('start', '')}-{edu.get('end', '')}")
    if r.get("certifications"):
        lines.append("【证书】" + "、".join(str(c) for c in r["certifications"]))
    return "\n".join(lines).strip()


# 官方查看器内读取 Vue resumeInfo（带 securityId 核对，参考 boss-agent-cli MIT 思路改写）
_OFFICIAL_VIEWER_JS = r"""
async (args) => {
    const resumeApi = window.top && window.top.iBossRoot && window.top.iBossRoot.resume;
    const geekId = args.geek_id || '';
    const jobId = args.job_id || '';
    const securityId = args.security_id || '';
    if (!resumeApi || typeof resumeApi.newChatResumeViewer !== 'function') {
        return {ok: false, error: 'page_resume_api_missing'};
    }
    if (!geekId) return {ok: false, error: 'missing_geek_id'};
    try {
        resumeApi.newChatResumeViewer({
            encryptGeekId: geekId, encryptUid: geekId,
            encryptJobId: jobId, encryptJid: jobId, securityId: securityId,
        }, {from: 'new-chat', source: 1});
    } catch (e) {
        return {ok: false, error: 'page_resume_open_failed'};
    }
    const usable = (info) => {
        if (!info || typeof info !== 'object' || info.hiddenResume === true) return false;
        const base = info.geekBaseInfo;
        if (base && typeof base === 'object' && (base.name || base.ageDesc || base.degreeCategory || base.workYearDesc)) return true;
        return ['geekWorkExpList', 'geekEduExpList', 'geekProjExpList'].some(k => Array.isArray(info[k]) && info[k].length > 0);
    };
    const securityOf = (vm) => {
        for (const item of [vm, vm && vm.$parent]) {
            if (!item) continue;
            const sid = (item.geekInfo && item.geekInfo.securityId) || (item.geek && item.geek.securityId);
            if (sid) return String(sid);
        }
        return '';
    };
    const collect = (rootVm, el) => {
        const stack = [];
        if (rootVm) stack.push(rootVm);
        if (el && typeof el.querySelectorAll === 'function') {
            for (const node of el.querySelectorAll('*')) if (node.__vue__) stack.push(node.__vue__);
        }
        const seen = new Set();
        while (stack.length) {
            const vm = stack.pop();
            if (!vm || seen.has(vm)) continue;
            seen.add(vm);
            if (usable(vm.resumeInfo)) {
                const sid = securityOf(vm);
                if (!securityId || sid === securityId) return vm.resumeInfo;
            }
            for (const kid of (vm.$children || [])) stack.push(kid);
        }
        return null;
    };
    const keys = ['geekBaseInfo','showExpectPosition','geekWorkExpList','geekProjExpList','geekEduExpList','jobCompetitive','geekCertificationList'];
    const bfields = ['name','gender','ageDesc','degreeCategory','workYearDesc','activeTimeDesc','large'];
    const deadline = Date.now() + 14000;
    while (Date.now() < deadline) {
        const nodes = document.querySelectorAll('.new-chat-resume-dialog-main-ui');
        for (let i = 0; i < nodes.length; i += 1) {
            let node = nodes[i], rootVm = null;
            for (let d = 0; node && d < 4; d += 1, node = node.parentElement) {
                if (node.__vue__) { rootVm = node.__vue__; break; }
            }
            const info = collect(rootVm, nodes[i]);
            if (!info) continue;
            const picked = {};
            for (const k of keys) {
                if (info[k] == null) continue;
                if (k === 'geekBaseInfo' && typeof info[k] === 'object') {
                    const b = {};
                    for (const f of bfields) if (info[k][f] != null && info[k][f] !== '') b[f] = info[k][f];
                    if (Object.keys(b).length) picked[k] = b;
                    continue;
                }
                picked[k] = JSON.parse(JSON.stringify(info[k]));
            }
            return {ok: true, geekDetailInfo: picked};
        }
        await new Promise(r => setTimeout(r, 100));
    }
    return {ok: false, error: 'page_resume_timeout'};
}
"""


async def _close_resume_dialogs(page: Page) -> None:
    """用弹窗自带的关闭按钮逐个关闭简历弹窗（不乱按 Esc）。"""
    try:
        for _ in range(3):
            closed = await page.evaluate(
                """() => {
                    const nodes = Array.from(document.querySelectorAll('.new-chat-resume-dialog-main-ui'))
                        .filter(el => el.getBoundingClientRect().width > 0);
                    if (!nodes.length) return false;
                    const n = nodes[nodes.length - 1];
                    const btn = n.querySelector('.close-btn, button[aria-label="关闭"], .dialog-close');
                    if (btn) { btn.click(); return true; }
                    return false;
                }"""
            )
            if not closed:
                break
            await asyncio.sleep(0.6)
    except Exception:
        pass


async def _open_and_capture_official(page: Page, geek_id: str, job_id: str, security_id: str) -> Optional[dict]:
    found_resp: list = []

    def _on_resp(resp) -> None:
        try:
            url = resp.url or ""
            if "/wapi/zpjob/view/geek/info" not in url:
                return
            q = parse_qs(urlsplit(url).query)
            r_uid = (q.get("uid") or [""])[0]
            r_sid = (q.get("securityId") or [""])[0]
            if geek_id and r_uid and r_uid != geek_id:
                return
            if security_id and r_sid and r_sid != security_id:
                return
            found_resp.append(resp)
        except Exception:
            pass

    page.on("response", _on_resp)
    try:
        vue_task = asyncio.create_task(
            page.evaluate(_OFFICIAL_VIEWER_JS, {"geek_id": geek_id, "job_id": job_id, "security_id": security_id})
        )
        # 网络响应可能比 Vue 渲染先就绪：先短等网络 5 秒，再收 Vue 结果
        for _ in range(25):
            if vue_task.done() or found_resp:
                break
            await asyncio.sleep(0.2)
        if not vue_task.done():
            for _ in range(45):
                if found_resp:
                    break
                await asyncio.sleep(0.2)
            vue_res = await vue_task
        else:
            vue_res = vue_task.result()
            if not (isinstance(vue_res, dict) and vue_res.get("ok")) and not found_resp:
                await asyncio.sleep(2)

        # 先信已核对 URL 参数的接口响应
        for resp in reversed(found_resp):
            try:
                data = await resp.json()
                pages.check_business_payload(data)
                info = extract_geek_detail_from_response(data)
                if is_usable_geek_detail(info):
                    return info
            except pages.RiskControlError:
                raise
            except Exception:
                pass

        if isinstance(vue_res, dict) and vue_res.get("ok"):
            info = vue_res.get("geekDetailInfo")
            if is_usable_geek_detail(info):
                return info
        return None
    finally:
        page.remove_listener("response", _on_resp)


def parse_pdf_viewer_url(iframe_src: str, base_origin: str = "https://www.zhipin.com") -> str:
    """从 pdf-viewer iframe 地址解出真实下载 URL（URL 解码 url 参数，相对路径补 origin）。"""
    if not iframe_src:
        return ""
    try:
        full_src = urljoin(base_origin, iframe_src)
        inner = (parse_qs(urlsplit(full_src).query).get("url") or [""])[0]
        if not inner:
            return ""
        # parse_qs 已对 url= 解码过一次；仅当结果仍未以 http(s)/ 开头时才视为二次编码再 unquote，
        # 避免把内部参数中的 %2B 等二次解码成 +，破坏签名或文件名。
        real = inner if (inner.startswith("https://") or inner.startswith("http://") or inner.startswith("/")) else unquote(inner)
        if real.startswith("/"):
            real = base_origin.rstrip("/") + real
        u = urlsplit(real)
        if not real.startswith("https://") or (u.hostname or "") not in ("www.zhipin.com", "zhipin.com"):
            return ""
        return real
    except Exception:
        return ""


def safe_pdf_path(name: str, cand_key: str) -> Path:
    d = _hr_resume_dir()
    clean_name = re.sub(r'[\\/:*?"<>|\s]+', "_", str(name or "候选人").strip())[:40] or "候选人"
    suffix = re.sub(r"[^a-zA-Z0-9]", "", cand_key)[-6:] or "000000"
    base = d / f"{clean_name}_{suffix}.pdf"
    if not base.exists():
        return base
    idx = 2
    while (d / f"{clean_name}_{suffix}_{idx}.pdf").exists():
        idx += 1
    return d / f"{clean_name}_{suffix}_{idx}.pdf"


async def download_attachment_pdf(page: Page, cand_name: str, cand_key: str, log: LogFn = None) -> dict:
    """打开附件简历预览并下载 PDF（校验 %PDF 文件头，重名绝不覆盖）。"""
    result = {"ok": False, "path": "", "text": "", "message": ""}
    try:
        btns = page.locator(".resume-btn-file, .btn.resume-btn-file, button:has-text('附件简历')")
        target = None
        for i in range(await btns.count()):
            b = btns.nth(i)
            try:
                if await b.is_visible(timeout=300) and not await b.is_disabled():
                    target = b
                    break
            except Exception:
                continue
        if target is None:
            result["message"] = "当前候选人无可用的「附件简历」按钮（未上传附件简历或按钮未解锁/未生成）"
            return result

        await target.click(timeout=4000)
        real_url = ""
        for _ in range(20):
            await asyncio.sleep(0.5)
            srcs = await page.evaluate(
                """() => Array.from(document.querySelectorAll('iframe[src*="pdf-viewer"]')).map(f => f.getAttribute('src') || '').filter(Boolean)"""
            )
            for s in srcs:
                real_url = parse_pdf_viewer_url(s)
                if real_url:
                    break
            if real_url:
                break
        if not real_url:
            result["message"] = "未能从附件简历预览弹窗解析到真实 PDF 地址"
            return result

        b64_res = await page.evaluate(
            """async (url) => {
                return await new Promise((resolve) => {
                    try {
                        const xhr = new XMLHttpRequest();
                        xhr.open('GET', url, true);
                        xhr.withCredentials = true;
                        xhr.responseType = 'arraybuffer';
                        xhr.timeout = 30000;
                        xhr.onload = () => {
                            if (xhr.status !== 200) { resolve({ok: false, status: xhr.status}); return; }
                            const bytes = new Uint8Array(xhr.response || new ArrayBuffer(0));
                            let binary = '';
                            const chunk = 0x8000;
                            for (let i = 0; i < bytes.length; i += chunk) {
                                binary += String.fromCharCode.apply(null, bytes.subarray(i, i + chunk));
                            }
                            resolve({ok: true, b64: btoa(binary)});
                        };
                        xhr.onerror = () => resolve({ok: false, status: -1});
                        xhr.ontimeout = () => resolve({ok: false, status: -2});
                        xhr.send();
                    } catch (e) { resolve({ok: false, status: -3, msg: String(e)}); }
                });
            }""",
            real_url,
        )
        if not b64_res.get("ok"):
            result["message"] = f"附件简历下载失败（HTTP {b64_res.get('status')}）"
            return result
        raw_bytes = base64.b64decode(b64_res["b64"])
        if not raw_bytes.startswith(b"%PDF"):
            result["message"] = "下载内容缺少 %PDF 文件头（非真实简历文件），已丢弃不留存"
            return result

        path = safe_pdf_path(cand_name, cand_key)
        path.write_bytes(raw_bytes)
        try:
            text = _pypdf_extract(raw_bytes) or ""
        except Exception:
            text = ""
        result.update({"ok": True, "path": str(path), "text": text.strip(), "message": "附件简历 PDF 下载并校验成功"})
        if log:
            await log("INFO", f"附件简历已保存：{path.name}（{len(raw_bytes)//1024} KB，提取文本 {len(text)} 字）")
    except Exception as e:
        result["message"] = f"附件简历处理异常：{str(e)[:100]}"
    finally:
        try:
            await page.evaluate(
                """() => {
                    const iframes = Array.from(document.querySelectorAll('iframe[src*="pdf-viewer"]'));
                    for (const f of iframes) {
                        let p = f;
                        for (let i = 0; i < 8 && p; i++, p = p.parentElement) {
                            const btn = p.querySelector && p.querySelector('.dialog-close, button[aria-label="关闭"], .close-btn');
                            if (btn) { btn.click(); return true; }
                        }
                    }
                    return false;
                }"""
            )
        except Exception:
            pass
    return result


def resolve_vision_model(vision_provider: str = "", vision_model: str = "") -> tuple[str, str]:
    """解析多模态模型：优先显式指定，其次当前多模态 provider，最后官方/自定义多模态模型。"""
    from ..provider_settings import load_settings

    settings = load_settings()
    templates = settings.get("cloud_models") or []
    custom_models = settings.get("custom_models") or []

    if vision_provider:
        model = vision_model
        if not model:
            for cm in custom_models:
                if f"custom:{cm.get('id')}" == vision_provider:
                    model = str(cm.get("model_id") or "")
            for tpl in templates:
                if f"cloud:{tpl.get('id')}" == vision_provider:
                    model = str(tpl.get("model_id") or "")
        return vision_provider, model

    cur_provider = settings.get("provider", "") or ""
    cur_model = settings.get("model", "") or ""
    if cur_provider.startswith("cloud:"):
        for tpl in templates:
            if f"cloud:{tpl.get('id')}" == cur_provider and tpl.get("multimodal"):
                return cur_provider, str(tpl.get("model_id") or "") or cur_model
    elif cur_provider.startswith("custom"):
        for cm in custom_models:
            if f"custom:{cm.get('id')}" == cur_provider and cm.get("multimodal"):
                return cur_provider, str(cm.get("model_id") or "") or cur_model

    for cm in custom_models:
        if cm.get("multimodal") and cm.get("api_key"):
            return f"custom:{cm.get('id')}", str(cm.get("model_id") or "")
    for tpl in templates:
        if tpl.get("multimodal"):
            return f"cloud:{tpl.get('id')}", str(tpl.get("model_id") or "")
    return "", ""


def _call_vision_messages_sync_ok(v_provider: str, v_model: str, system: str, messages: list[dict]) -> Awaitable[str]:
    from ..provider_core import complete_response_with_provider

    return complete_response_with_provider(v_provider, v_model, system, messages, max_tokens=4096, source="hr_screen_vision")


async def _try_canvas_vl(page: Page, card: dict, vision_provider: str, vision_model: str) -> dict:
    """Canvas 多模态兜底：尺寸检测拦截 300x150 节流 → 滚动分段截图 → 多模态转简历 JSON。"""
    v_provider, v_model = resolve_vision_model(vision_provider, vision_model)
    if not v_provider:
        return {"ok": False, "source": "", "message": "未拿到在线简历结构化数据，且未配置多模态模型，跳过 Canvas 兜底"}

    has_open = False
    try:
        has_open = bool(await page.evaluate(
            """() => Array.from(document.querySelectorAll('.new-chat-resume-dialog-main-ui, div.dialog-wrap.active')).some(el => el.getBoundingClientRect().width > 0)"""
        ))
    except Exception:
        pass
    if not has_open:
        return {"ok": False, "source": "", "message": "简历弹窗未打开，无法执行 Canvas 截图"}

    # 找正文 canvas 所在的 frame
    target_frame = page.main_frame
    for f in page.frames:
        try:
            found = await f.evaluate("() => !!document.querySelector('canvas')")
            if found and f != page.main_frame:
                target_frame = f
                break
        except Exception:
            continue

    dims_script = """() => {
        const c = document.querySelector('canvas');
        if (!c) return null;
        const p = c.parentElement;
        return {
            w: c.width, h: c.height,
            cssH: parseInt(c.style.height) || Math.round(c.getBoundingClientRect().height),
            containerH: (p && p.clientHeight > 50) ? p.clientHeight : (window.innerHeight || 600),
        };
    }"""
    dims = None
    try:
        dims = await target_frame.evaluate(dims_script)
    except Exception:
        pass
    if not dims or dims["w"] < 600 or dims["h"] < 300:
        try:
            await page.bring_to_front()
        except Exception:
            pass
        await asyncio.sleep(2.5)
        try:
            dims = await target_frame.evaluate(dims_script)
        except Exception:
            dims = None

    if not dims or dims["w"] < 600 or dims["h"] < 300:
        return {
            "ok": False,
            "source": "",
            "rate_limited": True,
            "message": f"简历 Canvas 未正常渲染（当前尺寸 {dims['w'] if dims else 0}x{dims['h'] if dims else 0}，疑似 300x150 节流占位）。建议冷却 30–60 分钟后再试，勿反复重开。",
        }

    dialog_loc = page.locator(".new-chat-resume-dialog-main-ui:visible, div.dialog-wrap.active:visible").last
    shots: list[bytes] = []
    try:
        shots.append(await dialog_loc.screenshot(timeout=8000))
    except Exception:
        try:
            shots.append(await page.screenshot(timeout=8000))
        except Exception:
            pass

    cont_h = max(200, int(dims.get("containerH") or 600))
    canvas_css_h = max(cont_h, int(dims.get("cssH") or dims["h"]))
    steps = min(3, max(0, (canvas_css_h // cont_h) - 1))
    for step in range(1, steps + 1):
        try:
            moved = await target_frame.evaluate(
                """(offsetY) => {
                    const c = document.querySelector('canvas');
                    if (!c) return false;
                    c.style.transform = 'translateY(-' + offsetY + 'px)';
                    return true;
                }""",
                step * cont_h,
            )
        except Exception:
            moved = False
        if moved:
            await asyncio.sleep(0.8)
            try:
                shots.append(await dialog_loc.screenshot(timeout=8000))
            except Exception:
                pass

    try:
        await target_frame.evaluate("() => { const c = document.querySelector('canvas'); if (c) c.style.transform = 'translateY(0px)'; }")
    except Exception:
        pass

    if not shots:
        return {"ok": False, "source": "", "message": "简历截图失败"}

    image_parts = [
        {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{base64.b64encode(b).decode('ascii')}"}}
        for b in shots[:4]
    ]
    prompt = (
        f"以下是候选人在线简历截图（候选人姓名预期为 {card.get('name', '')}）。只输出合法 JSON："
        '{"basic":{"name":"","age":"","degree":"","work_years":"","active":""},"expectation":{"position":"","salary":"","city":""},'
        '"advantage":"","work_experience":[{"company":"","position":"","start":"YYYY.MM","end":"至今或YYYY.MM","duration":"","responsibility":"","performance":""}],'
        '"project_experience":[{"name":"","role":"","start":"","end":"","description":"","performance":""}],'
        '"education":[{"school":"","major":"","degree":"","start":"","end":""}],"certifications":[]}。'
        "只写图片里确实存在的文字，不要编造；若截图明显是另一位候选人，返回 {\"wrong_person\": true}。"
    )
    try:
        messages = [{"role": "user", "content": image_parts + [{"type": "text", "text": prompt}]}]
        raw = await _call_vision_messages_sync_ok(v_provider, v_model, "你是简历图片结构化转录助手，只输出合法 JSON。", messages)
        obj = _extract_json_obj(raw) or {}
        if obj.get("wrong_person"):
            return {"ok": False, "source": "", "message": "Canvas 截图识别候选人与目标不一致，已丢弃防串人"}
        rj = geek_detail_to_resume_from_vl(obj)
        rt = resume_to_text(rj)
        if len(rt.strip()) < 60:
            return {"ok": False, "source": "", "message": "多模态识别出的简历文本过短，视为无效"}
        return {"ok": True, "source": "canvas_vl", "resume_json": rj, "resume_text": rt}
    except Exception as e:
        return {"ok": False, "source": "", "message": f"多模态兜底识别失败：{str(e)[:100]}"}


def geek_detail_to_resume_from_vl(obj: dict) -> dict:
    return {
        "basic": obj.get("basic") if isinstance(obj.get("basic"), dict) else {},
        "expectation": obj.get("expectation") if isinstance(obj.get("expectation"), dict) else {},
        "advantage": str(obj.get("advantage") or ""),
        "work_experience": obj.get("work_experience") if isinstance(obj.get("work_experience"), list) else [],
        "project_experience": obj.get("project_experience") if isinstance(obj.get("project_experience"), list) else [],
        "education": obj.get("education") if isinstance(obj.get("education"), list) else [],
        "certifications": [str(c) for c in (obj.get("certifications") or [])][:20] if isinstance(obj.get("certifications"), list) else [],
    }


async def fetch_online_resume(
    page: Page,
    card: dict,
    job: dict,
    *,
    download_pdf: bool = False,
    vision_provider: str = "",
    vision_model: str = "",
    allow_canvas_vl: bool = True,
    log: LogFn = None,
) -> dict:
    """读取一份候选人的简历正文（三级降级，调用前列表应已采集到内存）。"""
    out = {
        "ok": False,
        "resume_json": {},
        "resume_text": "",
        "source": "",
        "attachment_path": "",
        "rate_limited": False,
        "warnings": [],
    }

    geek_id = str(card.get("encrypt_geek_id") or "").strip()
    expect_id = str(card.get("expect_id") or "").strip()
    security_id = str(card.get("security_id") or "").strip()
    job_id = str(job.get("boss_job_id") or card.get("job_id") or "").strip()

    # 第 0 级（只读最快）：旧版 view/geek/info 接口
    if geek_id and job_id:
        try:
            params: dict[str, Any] = {"uid": geek_id, "encryptJid": job_id}
            if security_id:
                params["securityId"] = security_id
            data = await page_xhr_json(page, pages.API_VIEW_GEEK_LEGACY, params)
            msg = str(data.get("message") or data.get("msg") or "")
            info = extract_geek_detail_from_response(data)
            if is_usable_geek_detail(info):
                rj = geek_detail_to_resume(info)
                rt = resume_to_text(rj)
                out.update({"ok": True, "resume_json": rj, "resume_text": rt, "source": "view_geek_api"})
                if log:
                    await log("INFO", f"[简历接口] {card.get('name', '')}：直接拿到结构化简历（{len(rt)} 字）")
            else:
                if "旧简历接口已下线" not in msg and data.get("code") not in (0, None, ""):
                    out["warnings"].append(f"旧简历接口未返回正文（code={data.get('code')} {msg[:40]}），转官方页面查看器")
        except (pages.RiskControlError, pages.LoginRequiredError):
            raise
        except Exception as e:
            out["warnings"].append(f"只读简历接口异常（{str(e)[:50]}），转官方页面查看器")

    # 第 1 级：官方聊天页查看器
    if not out["ok"] and geek_id:
        try:
            if "/web/chat" not in (page.url or ""):
                await page.goto(pages.BOSS_CHAT_PAGE, wait_until="domcontentloaded", timeout=30000)
                await asyncio.sleep(3)
            await pages.assert_page_ok(page)
            info = await _open_and_capture_official(page, geek_id, job_id, security_id)
            if info and is_usable_geek_detail(info):
                rj = geek_detail_to_resume(info)
                rt = resume_to_text(rj)
                out.update({"ok": True, "resume_json": rj, "resume_text": rt, "source": "official_viewer"})
                if log:
                    await log("INFO", f"[官方查看器] {card.get('name', '')}：成功读取结构化简历（{len(rt)} 字）")
        except pages.RiskControlError:
            await _close_resume_dialogs(page)
            raise
        except pages.LoginRequiredError:
            await _close_resume_dialogs(page)
            raise
        except Exception as e:
            out["warnings"].append(f"官方查看器读取异常：{str(e)[:60]}")

    # 第 3 级兜底：Canvas + 多模态（仅在在线结构化数据未拿到时执行）
    if not out["ok"] and allow_canvas_vl and geek_id:
        try:
            has_open = bool(await page.locator(".new-chat-resume-dialog-main-ui").count())
            if not has_open:
                opened = await page.evaluate(
                    """(args) => {
                        const api = window.top && window.top.iBossRoot && window.top.iBossRoot.resume;
                        if (api && typeof api.newChatResumeViewer === 'function') {
                            api.newChatResumeViewer({encryptGeekId: args.g, encryptUid: args.g, encryptJobId: args.j, encryptJid: args.j, securityId: args.s}, {from: 'new-chat', source: 1});
                            return true;
                        }
                        return false;
                    }""",
                    {"g": geek_id, "j": job_id, "s": security_id},
                )
                if opened:
                    await asyncio.sleep(4)
            vl_res = await _try_canvas_vl(page, card, vision_provider, vision_model)
            if vl_res.get("rate_limited"):
                out["rate_limited"] = True
                out["warnings"].append(vl_res.get("message", "Canvas 疑似限流"))
            elif vl_res.get("ok"):
                out.update({"ok": True, "resume_json": vl_res["resume_json"], "resume_text": vl_res["resume_text"], "source": vl_res["source"]})
            else:
                out["warnings"].append(vl_res.get("message", "Canvas 兜底未成功"))
        except Exception as e:
            out["warnings"].append(f"Canvas 兜底异常：{str(e)[:80]}")

    await _close_resume_dialogs(page)

    # 可选附件简历 PDF（默认关闭，避免自动消耗下载权益）
    if download_pdf and not out["rate_limited"]:
        # 下载按钮通常在已打开的简历/候选人详情弹窗内：若弹窗已关闭且刚读到了正文，重新点开弹窗再下载
        if out.get("source"):
            try:
                has_dialog = bool(await page.locator(".resume-btn-file").count())
                if not has_dialog and geek_id:
                    await page.evaluate(
                        """(args) => {
                            const api = window.top && window.top.iBossRoot && window.top.iBossRoot.resume;
                            if (api && typeof api.newChatResumeViewer === 'function') {
                                api.newChatResumeViewer({encryptGeekId: args.g, encryptUid: args.g, encryptJobId: args.j, encryptJid: args.j, securityId: args.s}, {from: 'new-chat', source: 1});
                            }
                        }""",
                        {"g": geek_id, "j": job_id, "s": security_id},
                    )
                    await asyncio.sleep(3.5)
            except Exception:
                pass
        pdf_res = await download_attachment_pdf(page, str(card.get("name") or ""), f"{job.get('id', '')}_{geek_id or expect_id}", log)
        if pdf_res.get("ok"):
            out["attachment_path"] = pdf_res.get("path", "")
            pdf_text = pdf_res.get("text") or ""
            if pdf_text:
                out["resume_text"] = ((out.get("resume_text") or "") + "\n\n【附件简历 PDF】\n" + pdf_text).strip()
            if not out.get("resume_json"):
                out["resume_json"] = {"basic": {"name": card.get("name", "")}, "work_experience": []}
            if out.get("resume_text"):
                out["ok"] = True
                out["source"] = (out["source"] + "+pdf") if out.get("source") else "attachment_pdf"
        else:
            out["warnings"].append(pdf_res.get("message", "附件简历不可用"))

    if not out["ok"] and not out["warnings"]:
        out["warnings"].append("未能获取在线简历正文（可能需要简历查看权益，或候选人简历不可见）")
    return out
