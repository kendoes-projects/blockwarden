"""Screenshot every page in every theme at phone, tablet and desktop sizes, and report JS errors and
sideways overflow. For reviewing UI changes:  python tools/screenshots.py http://127.0.0.1:8899 user pass out/"""
import asyncio
import sys
from pathlib import Path

from playwright.async_api import async_playwright

BASE, USER, PASSWORD, OUT = sys.argv[1], sys.argv[2], sys.argv[3], Path(sys.argv[4])
PAGES = sys.argv[5].split(",") if len(sys.argv) > 5 else ["overview", "console", "players", "mods", "performance", "automation", "world", "configs", "crashes", "settings"]
LOOKS = sys.argv[6].split(",") if len(sys.argv) > 6 else ["stone:light", "stone:dark", "overgrown:light", "overgrown:dark", "nether:dark", "end:dark"]
SIZES = {"phone": (390, 844), "tablet": (820, 1180), "desktop": (1440, 900)}


async def main():
    OUT.mkdir(parents=True, exist_ok=True)
    problems = []
    async with async_playwright() as p:
        browser = await p.chromium.launch()
        for size, (w, h) in SIZES.items():
            for look in LOOKS:
                name, daynight = look.split(":")
                ctx = await browser.new_context(viewport={"width": w, "height": h})
                await ctx.add_init_script(f"localStorage.setItem('bw-look','{name}');localStorage.setItem('bw-daynight','{daynight}')")
                page = await ctx.new_page()
                page.on("pageerror", lambda e, s=size, lk=look: problems.append(f"{s} {lk}: {e}"))
                await page.goto(BASE + "/")
                await page.wait_for_selector("#login-user")
                await page.fill("#login-user", USER)
                await page.fill("#password", PASSWORD)
                await page.click("#login-submit")
                await page.wait_for_selector("#app:not([hidden])")
                for pg in PAGES:
                    await page.evaluate(f"location.hash='#{pg}'")
                    await page.wait_for_timeout(900)
                    sw = await page.evaluate("document.documentElement.scrollWidth")
                    if sw > w + 1:
                        problems.append(f"{size} {look} {pg}: page is {sw}px wide (screen {w})")
                    await page.screenshot(path=str(OUT / f"{size}-{name}-{daynight}-{pg}.png"), full_page=size != "desktop")
                await ctx.close()
        await browser.close()
    print("\n".join(problems) or "no problems")


asyncio.run(main())
