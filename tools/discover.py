#!/usr/bin/env python3
"""Attended discovery session for feueron.

Opens a *visible* browser on the feueron login page. You log in yourself and
click through feueron; this script records what the pages load so we can find
URLs, selectors and (ideally) JSON endpoints for new features.

    .venv/bin/python tools/discover.py [--org "Musterstadt, FF"]

Commands in the terminal while the browser is open:
    s [label]   snapshot the current page (HTML of all frames, screenshot, URL)
    n <note>    write a note into the log (e.g. "clicked Personal > Suche")
    q           quit

With --auto no terminal input is needed: every page you navigate to is
snapshotted automatically, and closing the browser window ends the session.

Output goes to ./.discovery/<timestamp>/ . It CONTAINS PERSONAL DATA from
feueron (names, addresses, ...). It is git-ignored; delete it when done and
never commit or share it. Passwords typed into the login form are not
recorded (POST bodies of login.do are skipped).
"""
from __future__ import annotations

import argparse
import asyncio
import datetime as dt
import json
import os
import re
import sys
from pathlib import Path

from playwright.async_api import Request, Response, async_playwright

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from feueron_mobile.feueron import selectors as S  # noqa: E402

BASE = os.environ.get("FEUERON_BASE_URL", "https://feueron.de/feueron").rstrip("/")
SKIP_EXT = re.compile(r"\.(css|js|png|jpe?g|gif|svg|woff2?|ttf|ico|map)(\?|$)", re.I)
MAX_BODY = 2_000_000


def slug(text: str) -> str:
    return re.sub(r"[^A-Za-z0-9]+", "-", text).strip("-")[:60] or "page"


class Recorder:
    def __init__(self, out: Path):
        self.out = out
        self.bodies = out / "responses"
        self.bodies.mkdir(parents=True)
        self.log = (out / "requests.jsonl").open("a", encoding="utf-8")
        self.count = 0

    def write(self, entry: dict) -> None:
        entry["time"] = dt.datetime.now().isoformat(timespec="seconds")
        self.log.write(json.dumps(entry, ensure_ascii=False) + "\n")
        self.log.flush()

    async def on_response(self, response: Response) -> None:
        req: Request = response.request
        if SKIP_EXT.search(req.url) or req.resource_type not in {"document", "xhr", "fetch"}:
            return
        self.count += 1
        ctype = response.headers.get("content-type", "")
        entry = {
            "n": self.count, "type": req.resource_type, "method": req.method,
            "url": req.url, "status": response.status, "content_type": ctype,
        }
        if req.method not in ("GET", "HEAD", "OPTIONS") and S.LOGIN_PATH not in req.url:
            entry["post_data"] = (req.post_data or "")[:20000]
        # documents too: feueron's pickers (e.g. kombimenu.do) are popups that close before a
        # snapshot can be taken. The login page is skipped.
        keep_doc = (req.resource_type == "document" and "html" in ctype
                    and S.LOGIN_PATH not in req.url)
        if (req.resource_type in {"xhr", "fetch"} or keep_doc) and response.ok:
            try:
                body = await response.body()
            except Exception:  # noqa: BLE001 - redirects/aborted responses have no body
                body = b""
            if body and len(body) <= MAX_BODY:
                ext = "json" if "json" in ctype else "html" if keep_doc else "txt"
                # entry["n"], not self.count: other responses may have counted meanwhile
                name = f"{entry['n']:04d}-{slug(req.url.split('?')[0].rsplit('/', 1)[-1])}.{ext}"
                (self.bodies / name).write_bytes(body)
                entry["body_file"] = f"responses/{name}"
        self.write(entry)
        print(f"  [{req.resource_type:8}] {req.method} {response.status} {req.url[:120]}")


async def snapshot(page, out: Path, n: int, label: str) -> None:
    folder = out / f"snap-{n:02d}-{slug(label or page.url.split('#')[-1])}"
    folder.mkdir()
    (folder / "url.txt").write_text(f"{page.url}\n{await page.title()}\n", encoding="utf-8")
    for i, frame in enumerate(page.frames):
        try:
            html = await frame.content()
        except Exception:  # noqa: BLE001
            continue
        (folder / f"frame-{i}-{slug(frame.name or frame.url)}.html").write_text(html, encoding="utf-8")
    await page.screenshot(path=folder / "screenshot.png", full_page=True)
    print(f"  snapshot saved: {folder}")


async def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--org", default=os.environ.get("FEUERON_ORGANISATION", ""),
                    help="preselect this organisation on the login page")
    ap.add_argument("--auto", action="store_true",
                    help="snapshot every navigation; stop when the browser is closed")
    args = ap.parse_args()

    out = Path(".discovery") / dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    rec = Recorder(out)
    print(f"Recording to {out}  (contains personal data – do not commit/share)")

    async with async_playwright() as pw:
        browser = await pw.chromium.launch(headless=False)
        context = await browser.new_context(locale="de-DE", timezone_id="Europe/Berlin",
                                            viewport={"width": 1280, "height": 900})
        context.on("response", lambda r: asyncio.ensure_future(rec.on_response(r)))
        page = await context.new_page()
        context.on("page", lambda p: print(f"  new tab opened: {p.url}"))
        await page.goto(BASE + S.LOGIN_PATH)
        if args.org:
            from feueron_mobile.feueron.client import _SELECT_ORG_JS
            idx = await page.evaluate(_SELECT_ORG_JS, [S.SEL_ORG_SELECT, S.SEL_ORG_WIDGET, args.org])
            print(f"  organisation preselected (index {idx})" if idx >= 0
                  else f"  organisation {args.org!r} not found – select it manually")
        snaps = 0
        if args.auto:
            closed = asyncio.Event()
            browser.on("disconnected", lambda _: closed.set())
            page.on("close", lambda _: closed.set())
            pending: list[asyncio.Task] = []

            async def auto_snap(pg, frame) -> None:
                nonlocal snaps
                if frame != pg.main_frame:
                    return
                await asyncio.sleep(2.5)  # let jqx grids load their data
                snaps += 1
                try:
                    name = "" if pg is page else "popup-" + pg.url.split("?")[0].rsplit("/", 1)[-1]
                    await snapshot(pg, out, snaps, name)
                except Exception as exc:  # noqa: BLE001 - page may be gone already
                    print(f"  snapshot skipped: {exc}")

            def watch(pg) -> None:
                # feueron opens pickers (Dienstart, Thema, Personen, ...) as popup windows
                pg.on("framenavigated",
                      lambda f: pending.append(asyncio.ensure_future(auto_snap(pg, f))))

            watch(page)
            context.on("page", watch)
            print("Log in in the browser window and navigate. Close the window when done.")
            await closed.wait()
            await asyncio.gather(*pending, return_exceptions=True)
            print(f"Done. Files in {out}")
            return

        print("Log in in the browser window, then navigate. Commands: s [label] | n <note> | q")
        while True:
            line = (await asyncio.to_thread(input, "> ")).strip()
            cmd, _, rest = line.partition(" ")
            current = context.pages[-1] if context.pages else page
            if cmd == "q":
                break
            if cmd == "s":
                snaps += 1
                await snapshot(current, out, snaps, rest)
            elif cmd == "n":
                rec.write({"note": rest, "url": current.url})
            elif cmd:
                print("unknown command; use s [label] | n <note> | q")
        await browser.close()
    print(f"Done. Files in {out}")


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except (KeyboardInterrupt, EOFError):
        pass
