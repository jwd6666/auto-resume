"""探针：用已登录 profile 验证智联新版搜索 URL 是否出卡片（不投递）。"""
import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
if sys.platform == "win32":
    asyncio.set_event_loop_policy(asyncio.WindowsProactorEventLoopPolicy())

from patchright.async_api import async_playwright

from app.core.config import PROFILES_DIR
from app.services import app_settings
from app.services.browser_path import resolve
from app.services.profile_guard import prepare

TASK = sys.argv[1] if len(sys.argv) > 1 else "d32bfec76fcf"
KW = "web%E5%89%8D%E7%AB%AF"
URLS = [
    ("kw-only", f"https://www.zhaopin.com/jobs/?kw={KW}"),
    ("jl489+kw", f"https://www.zhaopin.com/jobs/?jl=489&kw={KW}"),
    ("jl780+kw", f"https://www.zhaopin.com/jobs/?jl=780&kw={KW}"),
    ("old-sou", "https://www.zhaopin.com/sou/"),
]


async def main():
    prof = PROFILES_DIR / TASK
    cand = resolve(app_settings.get("browser_mode", "auto"))
    prepare(prof, cand)
    async with async_playwright() as pw:
        ctx = await pw.chromium.launch_persistent_context(
            user_data_dir=str(prof), executable_path=cand.path, headless=True,
            no_viewport=True, locale="zh-CN", timezone_id="Asia/Shanghai",
        )
        page = ctx.pages[0] if ctx.pages else await ctx.new_page()
        for label, url in URLS:
            try:
                await page.goto(url, wait_until="domcontentloaded", timeout=35000)
                await page.wait_for_timeout(3500)
                n = await page.evaluate("() => document.querySelectorAll('div.job-card').length")
                first = await page.evaluate(
                    "() => (document.querySelector('.job-card__title-main')?.innerText || '').trim()"
                )
                head = await page.evaluate(
                    "() => (document.querySelector('.home-header__nav__item--logo a')?.innerText || '').trim()"
                )
                print(f"{label}: final={page.url} cards={n} first={first!r} city={head!r}")
            except Exception as e:
                print(f"{label} ERR {e}")
        await ctx.close()


asyncio.run(main())
