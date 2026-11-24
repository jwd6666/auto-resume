"""探针：验证智联搜索页 URL 格式与列表选择器（只读）。"""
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

TASK_ID = sys.argv[1] if len(sys.argv) > 1 else "d32bfec76fcf"
CANDIDATES = [
    "https://www.zhaopin.com/sou/jl765/",
    "https://www.zhaopin.com/jobs/?pageMode=search&kw=web",
    "https://www.zhaopin.com/jobs/?jl=765&pageMode=search&kw=web",
    "https://www.zhaopin.com/jobs/?jl=100010000&pageMode=search&kw=web",
]


async def main():
    cand = resolve(app_settings.get("browser_mode", "auto"))
    prof = PROFILES_DIR / TASK_ID
    prepare(prof, cand)
    async with async_playwright() as pw:
        ctx = await pw.chromium.launch_persistent_context(
            user_data_dir=str(prof), executable_path=cand.path, headless=True,
            no_viewport=True, locale="zh-CN", timezone_id="Asia/Shanghai",
        )
        page = ctx.pages[0] if ctx.pages else await ctx.new_page()
        for url in CANDIDATES:
            try:
                await page.goto(url, wait_until="domcontentloaded", timeout=30000)
            except Exception as e:
                print(url, "GOTO ERR", e)
                continue
            await page.wait_for_timeout(3500)
            info = await page.evaluate(
                """() => {
                  const t = (document.title || '').slice(0, 40);
                  const cards = document.querySelectorAll('div.job-card').length;
                  const oldItems = document.querySelectorAll('div.joblist-box__item').length;
                  const first = (document.querySelector('.job-card__title-main')?.innerText || '').trim();
                  const body = (document.body.innerText || '');
                  const kwInput = !!document.querySelector("input[placeholder*='职位'], input[name='kw'], input[class*='search']");
                  return { title: t, cards, oldItems, first, kwInput, snippet: body.replace(/\\s+/g,' ').slice(0, 120) };
                }"""
            )
            print(f"\n{url}\n  final={page.url}\n  {info}")
        await ctx.close()


asyncio.run(main())
