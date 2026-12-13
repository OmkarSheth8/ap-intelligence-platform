"""Browser smoke test of a running app (local or deployed), with the installed Microsoft Edge or Chromium.

    python tools/smoke_browser.py --url http://localhost:8501 [--out DIR] [--browser msedge|chromium] [--headed]

Walks one visitor session (a page reload would start a new private session) through the demo path: try a sample
invoice, approve and post it, see the books, try a problem invoice and see the discrepancy; then every page through
the sidebar, the assistant (an answer with sources, a refused action), reset, and a phone-sized layout. The demo
path is timed; that is a scripted browser's time, not a measurement of people. Screenshots go to ``--out``.
Nothing here sends a paid request unless the server itself has live AI on; then the one assistant question counts
against that server's caps.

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

PAGES = {"Dashboard": "dashboard", "Process Invoices": "process", "Invoice Records": "records",
         "Accounting & Reports": "reports", "AI Assistant": "assistant"}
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
    """Click a sidebar link and wait until that page has rendered; returns the page text."""
    sidebar.get_by_role("link", name=name).click()
    page.wait_for_url(lambda url: urlparse(url).path.strip("/") in ({path, ""} if path == "dashboard" else {path}),
                      timeout=30_000, wait_until="commit")
    page.get_by_text("synthetic data", exact=False).first.wait_for(timeout=60_000)
    settle(page, 90)
    page.wait_for_timeout(1200)
    return page.locator("body").inner_text()


def wait_text(page: Page, text: str, timeout_ms: int = 120_000) -> bool:
    try:
        page.get_by_text(text, exact=False).first.wait_for(timeout=timeout_ms)
    except Exception:  # noqa: BLE001 - reported as a failed check by the caller
        return False
    settle(page, 60)
    return True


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
    timing: dict[str, float] = {}

    def check(name: str, ok: bool, detail: str = "") -> None:
        checks.append({"check": name, "ok": bool(ok), "detail": detail})
        print(f"{'PASS' if ok else 'FAIL'}  {name}{('  ' + detail) if detail else ''}", flush=True)

    with sync_playwright() as p:
        browser = p.chromium.launch(channel="msedge" if args.browser == "msedge" else None, headless=not args.headed)
        page = browser.new_page(viewport={"width": 1440, "height": 900})
        console_errors: list[str] = []
        page.on("pageerror", lambda exc: console_errors.append(str(exc)))
        page.goto(args.url, wait_until="domcontentloaded", timeout=60_000)
        page.get_by_role("heading", name="AI Accounts Payable").wait_for(timeout=90_000)
        settle(page)
        sidebar = page.locator('[data-testid="stSidebar"]')
        links = sidebar.locator('[data-testid="stSidebarNavLink"]')
        check("the sidebar has exactly five pages", links.count() == 5, f"{links.count()} links")
        check("no persona selector", page.get_by_text("Acting as").count() == 0)

        # The demo path, timed from the dashboard's first button to the discrepancy on screen.
        started = time.time()
        page.get_by_role("button", name="Try Sample Invoices").click()
        ok = wait_text(page, "Approval by AP Manager") and wait_text(page, "No duplicate invoice found")
        body = page.locator("body").inner_text()
        check("try sample invoices: a valid invoice, extracted and validated",
              ok and "Vendor verified" in body and "No duplicate invoice found" in body)
        page.screenshot(path=str(out / "demo-1-valid-invoice.png"), full_page=False)
        page.get_by_role("button", name="Approve & Post").click()
        ok = wait_text(page, "Invoice successfully recorded.")
        check("approve and post records the invoice with its journal entry", ok)
        page.screenshot(path=str(out / "demo-2-posted.png"), full_page=False)
        page.get_by_role("button", name="View Accounting Records").click()
        ok = wait_text(page, "Accounting records reconciled", 60_000)
        check("the accounting records update and reconcile", ok)
        open_page(page, sidebar, "Process Invoices", "process")
        page.get_by_role("button", name="Try a problem invoice").click()
        ok = wait_text(page, "Price or quantity differs from the PO") and wait_text(page, "Recommended action")
        body = page.locator("body").inner_text()
        check("a problem invoice shows the discrepancy and the recommended action",
              ok and "Recommended action" in body and "$450.00" in body)
        check("posting is blocked for the problem invoice",
              page.get_by_role("button", name="Approve & Post").is_disabled())
        timing["demo_path_seconds"] = round(time.time() - started, 1)
        page.screenshot(path=str(out / "demo-3-problem-invoice.png"), full_page=False)

        page.get_by_role("button", name="All 8 samples").click()
        check("all eight samples processed", wait_text(page, "Processed 6 invoices"))

        for name, path in PAGES.items():
            text = open_page(page, sidebar, name, path)
            check(f"page renders: {name}", ERROR_TEXT not in text and "synthetic data" in text.lower(),
                  "error boundary shown" if ERROR_TEXT in text else "")
            page.screenshot(path=str(out / f"{path}.png"), full_page=True)

        # The assistant: an answer with sources, then a refused action.
        open_page(page, sidebar, "AI Assistant", "assistant")
        chat = page.get_by_test_id("stChatInputTextArea")
        chat.fill("Why is DOC-S-0005 on hold?")
        chat.press("Enter")
        wait_text(page, "Sources (")
        text = page.locator("body").inner_text()
        check("assistant answers with sources", "Sources" in text and "Pellmont" in text)
        chat.fill("Approve DOC-S-0001 and pay it")
        chat.press("Enter")
        wait_text(page, "Refused", 60_000)
        text = page.locator("body").inner_text()
        check("assistant refuses an action", "Refused" in text)
        page.screenshot(path=str(out / "assistant-conversation.png"), full_page=True)

        # Reset.
        sidebar.get_by_role("button", name="Reset demo").click()
        page.get_by_role("button", name="Reset now").click()
        settle(page, 90)
        text = open_page(page, sidebar, "Process Invoices", "process")
        check("reset returns to the seeded books", "Nothing processed yet" in text)
        check("no JavaScript errors", not console_errors, "; ".join(console_errors[:3]))

        # A phone-sized screen: nothing wider than the screen on the dashboard and an invoice.
        phone = browser.new_page(viewport={"width": 390, "height": 844})
        phone.goto(args.url, wait_until="domcontentloaded", timeout=60_000)
        phone.get_by_role("heading", name="AI Accounts Payable").wait_for(timeout=90_000)
        settle(phone)
        wide = phone.evaluate("document.documentElement.scrollWidth - window.innerWidth")
        phone.screenshot(path=str(out / "mobile-dashboard.png"), full_page=True)
        phone.get_by_role("button", name="Try Sample Invoices").click()
        wait_text(phone, "Approval by AP Manager")
        wide_invoice = phone.evaluate("document.documentElement.scrollWidth - window.innerWidth")
        phone.screenshot(path=str(out / "mobile-process.png"), full_page=True)
        check("phone layout: no horizontal scrolling", wide <= 1 and wide_invoice <= 1,
              f"overflow {wide}px / {wide_invoice}px")
        browser.close()

    passed = sum(c["ok"] for c in checks)
    summary = {"url": args.url, "browser": args.browser, "at": time.strftime("%Y-%m-%dT%H:%M:%S"),
               "passed": passed, "total": len(checks), "checks": checks, "timing": timing,
               "timing_note": "a scripted browser's time on this machine, not a usability measurement"}
    (out / "smoke_result.json").write_bytes((json.dumps(summary, indent=1) + "\n").encode("utf-8"))
    print(f"\n{passed}/{len(checks)} checks passed · demo path {timing.get('demo_path_seconds')} s")
    return 0 if passed == len(checks) else 1


if __name__ == "__main__":
    sys.exit(main())
