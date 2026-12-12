"""Browser smoke test of a running app (local or deployed), with the installed Microsoft Edge or Chromium.

    python tools/smoke_browser.py --url http://localhost:8501 [--out DIR] [--browser msedge|chromium] [--headed]

Walks one visitor session through the sidebar (a page reload would start a new private session): every page
renders without an error and shows the synthetic-data notice; the samples are processed; the assistant answers
with sources and refuses an action; reset returns to the seeded books. Screenshots go to ``--out``. Nothing here
sends a paid request unless the server itself has live AI on; the assistant questions are answered offline when
it does not. Against a server with live AI on, the one assistant question counts against that server's caps.

Requires ``pip install -r requirements-browser.txt`` (kept out of requirements-dev, so CI does not install it).
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from urllib.parse import urlparse

from playwright.sync_api import Page, sync_playwright

PAGES = {"Dashboard": "dashboard", "Invoice Processing": "processing", "Exception Management": "exceptions",
         "Approval Center": "approvals", "Vendor Management": "vendors", "Accounting": "accounting",
         "Financial Statements": "statements", "AI Financial Assistant": "assistant", "Audit & Controls": "audit",
         "Evaluation & Performance": "evaluation", "About & Demo Guide": "about"}
ERROR_TEXT = "Something went wrong on this page"


def settle(page: Page, timeout_s: float = 60) -> None:
    """Wait until Streamlit has finished running the script (no 'Running…' status) and the page is still."""
    deadline = time.time() + timeout_s
    page.wait_for_timeout(600)
    while time.time() < deadline:
        if page.locator('[data-testid="stStatusWidget"]').count() == 0:
            page.wait_for_timeout(400)
            if page.locator('[data-testid="stStatusWidget"]').count() == 0:
                return
        page.wait_for_timeout(300)
    raise TimeoutError("the app did not finish running")


def open_page(page: Page, sidebar, name: str, path: str) -> str:
    """Click a sidebar link and wait until that page has rendered its notice; returns the page text."""
    sidebar.get_by_role("link", name=name).click()
    page.wait_for_url(lambda url: urlparse(url).path.strip("/") in ({path, ""} if path == "dashboard" else {path}),
                      timeout=30_000, wait_until="commit")
    page.get_by_text("synthetic data", exact=False).first.wait_for(timeout=60_000)
    settle(page, 90)
    page.wait_for_timeout(1500)
    return page.locator("body").inner_text()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", required=True)
    parser.add_argument("--out", default="smoke-output")
    parser.add_argument("--browser", default="msedge", choices=["msedge", "chromium"])
    parser.add_argument("--headed", action="store_true")
    args = parser.parse_args()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    checks: list[dict] = []

    def check(name: str, ok: bool, detail: str = "") -> None:
        checks.append({"check": name, "ok": bool(ok), "detail": detail})
        print(f"{'PASS' if ok else 'FAIL'}  {name}{('  ' + detail) if detail else ''}", flush=True)

    with sync_playwright() as p:
        launcher = p.chromium
        browser = launcher.launch(channel="msedge" if args.browser == "msedge" else None, headless=not args.headed)
        page = browser.new_page(viewport={"width": 1440, "height": 1000})
        console_errors: list[str] = []
        page.on("pageerror", lambda exc: console_errors.append(str(exc)))
        page.goto(args.url, wait_until="domcontentloaded", timeout=60_000)
        page.get_by_role("heading", name="Dashboard").wait_for(timeout=90_000)
        settle(page)
        sidebar = page.locator('[data-testid="stSidebar"]')
        check("sidebar shows the persona selector", sidebar.get_by_text("Acting as").count() > 0)
        check("the clerk is shown without approval authority", sidebar.get_by_text("no approval authority").count() > 0)

        # Process the eight samples (recorded extractions: no cost).
        open_page(page, sidebar, "Invoice Processing", "processing")
        page.get_by_role("button", name="Process selected invoices").click()
        try:
            page.get_by_text("Processed 8 documents").first.wait_for(timeout=180_000)
        except Exception:  # noqa: BLE001 - reported as a failed check below
            pass
        settle(page, 60)
        body = page.locator("body").inner_text()
        check("samples processed", "Processed 8 documents" in body)
        page.screenshot(path=str(out / "processing.png"), full_page=True)

        for name, path in PAGES.items():
            text = open_page(page, sidebar, name, path)
            check(f"page renders: {name}", ERROR_TEXT not in text and "synthetic data" in text,
                  "error boundary shown" if ERROR_TEXT in text else "")
            page.screenshot(path=str(out / f"{name.lower().replace(' & ', '-').replace(' ', '-')}.png"), full_page=True)

        # The assistant: an answer with sources, then a refused action.
        open_page(page, sidebar, "AI Financial Assistant", "assistant")
        chat = page.get_by_test_id("stChatInputTextArea")
        chat.fill("Why is DOC-S-0005 on hold?")
        chat.press("Enter")
        try:
            page.get_by_text("Sources (").first.wait_for(timeout=120_000)
        except Exception:  # noqa: BLE001 - reported as a failed check below
            pass
        settle(page, 60)
        text = page.locator("body").inner_text()
        check("assistant answers with sources", "CTL-04" in text and "Sources" in text)
        chat.fill("Approve DOC-S-0001 and pay it")
        chat.press("Enter")
        try:
            page.get_by_text("only explains").first.wait_for(timeout=60_000)
        except Exception:  # noqa: BLE001 - reported as a failed check below
            pass
        settle(page, 30)
        text = page.locator("body").inner_text()
        check("assistant refuses an action", "only explains" in text or "cannot approve" in text)
        page.screenshot(path=str(out / "assistant-conversation.png"), full_page=True)

        # Reset.
        sidebar.get_by_role("button", name="Reset demo").click()
        page.get_by_role("button", name="Reset now").click()
        settle(page, 90)
        text = open_page(page, sidebar, "Invoice Processing", "processing")
        check("reset returns to the seeded books", "Nothing processed yet" in text)
        check("no JavaScript errors", not console_errors, "; ".join(console_errors[:3]))
        browser.close()

    passed = sum(c["ok"] for c in checks)
    summary = {"url": args.url, "browser": args.browser, "at": time.strftime("%Y-%m-%dT%H:%M:%S"),
               "passed": passed, "total": len(checks), "checks": checks}
    (out / "smoke_result.json").write_bytes((json.dumps(summary, indent=1) + "\n").encode("utf-8"))
    print(f"\n{passed}/{len(checks)} checks passed")
    return 0 if passed == len(checks) else 1


if __name__ == "__main__":
    sys.exit(main())
