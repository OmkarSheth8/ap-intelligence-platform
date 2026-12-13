"""Browser smoke test of a running app (local or deployed), with the installed Microsoft Edge or Chromium.

    python tools/smoke_browser.py --url http://localhost:8501 [--out DIR] [--browser msedge|chromium] [--headed]

Checks the four pages empty (the Dashboard showing zeros), then uploads the repository's demo invoice files (test fixtures whose extractions
are recorded, so no AI call is made unless the server itself has live AI on) in two batches, opens an invoice,
approves and posts it, and checks the Dashboard figures, the batch history, the reports and the floating assistant on every page. Then
the session lifecycle as a browser sees it: a reload, a new tab and a second visitor each get an empty workspace,
while page changes keep the data. Finally a phone-sized layout. The upload-to-posted path is timed; that is a
scripted browser's time, not a measurement of people. Screenshots go to ``--out``.

Requires ``pip install -r requirements-browser.txt`` (kept out of requirements-dev, so CI does not install it).
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
from pathlib import Path
from urllib.parse import urlparse

from playwright.sync_api import Page, sync_playwright

PAGES = {"Dashboard": "dashboard", "Upload Invoices": "upload", "Invoice Records": "records",
         "Accounting & Reports": "reports"}
HEADINGS = {"dashboard": "Dashboard", "upload": "AI Accounts Payable", "records": "Invoice Records",
            "reports": "Accounting & Reports"}
AMOUNT = re.compile(r"-?\$[\d,]+\.\d\d")
ERROR_TEXT = "Something went wrong on this page"
SAMPLES = Path(__file__).resolve().parents[1] / "data" / "samples"
EMPTY_RECORDS = "No invoices have been processed yet."
EMPTY_REPORTS = "Process and post invoices to generate accounting records."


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


def page_path(url: str) -> str:
    """The app's page path, without the ``~/+/`` prefix Streamlit Community Cloud serves the app under."""
    path = urlparse(url).path.strip("/")
    return path[len("~/+"):].strip("/") if path.startswith("~/+") else path


def open_page(page: Page, sidebar, name: str, path: str) -> str:
    """Click a sidebar link and wait until that page has rendered; returns the page text."""
    sidebar.get_by_role("link", name=name).click()
    page.wait_for_url(lambda url: page_path(url) in ({path, ""} if path == "dashboard" else {path}),
                      timeout=30_000, wait_until="commit")
    page.get_by_role("heading", name=HEADINGS[path]).first.wait_for(timeout=60_000)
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


def start(page: Page, url: str) -> None:
    page.goto(url, wait_until="domcontentloaded", timeout=60_000)
    page.get_by_role("heading", name="Dashboard").first.wait_for(timeout=90_000)
    page.get_by_text("Accounts Payable Aging").first.wait_for(timeout=60_000)
    settle(page)


def upload(page: Page, names: list[str]) -> bool:
    page.set_input_files('input[type="file"]', [str(SAMPLES / n) for n in names])
    settle(page)
    page.get_by_role("button", name="Process Invoices").click()
    try:            # the upload box is emptied once the batch is processed, and its button goes with it
        page.get_by_role("button", name="Process Invoices").wait_for(state="detached", timeout=180_000)
    except Exception:  # noqa: BLE001 - reported as a failed check by the caller
        return False
    return wait_text(page, "Invoices processed")


def fab(page: Page):
    return page.locator(".st-key-chat_fab button:visible").first


def ask(page: Page, question: str) -> str:
    box = page.locator('.st-key-chat_panel input[type="text"]').first
    box.fill(question)
    page.locator(".st-key-chat_panel").get_by_role("button", name="Send").click()
    settle(page)
    page.wait_for_timeout(800)
    return page.locator(".st-key-chat_panel").inner_text()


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
    samples = sorted(p.name for p in SAMPLES.iterdir() if p.suffix in (".pdf", ".docx", ".xlsx"))

    def check(name: str, ok: bool, detail: str = "", *, text: str | None = None) -> None:
        if not ok and text is not None:          # what the page said, for a failed check
            (out / f"failed-{len(checks) + 1}.txt").write_bytes(text.encode("utf-8"))
        checks.append({"check": name, "ok": bool(ok), "detail": detail})
        print(f"{'PASS' if ok else 'FAIL'}  {name}{('  ' + detail) if detail else ''}", flush=True)

    with sync_playwright() as p:
        browser = p.chromium.launch(channel="msedge" if args.browser == "msedge" else None, headless=not args.headed)
        context = browser.new_context(viewport={"width": 1440, "height": 900})
        page = context.new_page()
        console_errors: list[str] = []
        page.on("pageerror", lambda exc: console_errors.append(str(exc)))
        start(page, args.url)
        sidebar = page.locator('[data-testid="stSidebar"]')
        links = sidebar.locator('[data-testid="stSidebarNavLink"]')
        names = [links.nth(i).inner_text().strip().split("\n")[-1] for i in range(links.count())]
        check("the sidebar has exactly four pages", names == list(PAGES), ", ".join(names))
        body = page.locator("body").inner_text()
        check("the landing page is the Dashboard, every figure zero",
              "Financial overview" in body and "No transactions yet" in body
              and set(AMOUNT.findall(body)) == {"$0.00"}, text=body)
        page.screenshot(path=str(out / "1-dashboard-empty.png"))
        page.get_by_role("button", name="Upload Invoices").click()
        page.get_by_role("heading", name="AI Accounts Payable").wait_for(timeout=60_000)
        settle(page)
        body = page.locator("body").inner_text()
        check("the Dashboard button opens the upload page, with nothing preloaded",
              "upload" in urlparse(page.url).path and "Automatically extract, categorize and validate invoices" in body
              and "This is a portfolio demonstration project." in body and "$" not in body, text=body)
        text = open_page(page, sidebar, "Invoice Records", "records")
        check("invoice records start empty", EMPTY_RECORDS in text)
        text = open_page(page, sidebar, "Accounting & Reports", "reports")
        tabs = [t.strip() for t in page.get_by_role("tab").all_inner_texts()]
        check("reports start empty with seven tabs", EMPTY_REPORTS in text and len(tabs) == 7, ", ".join(tabs))

        # The floating assistant on every page: it opens over the page, which stays where it is.
        for name, path in PAGES.items():
            open_page(page, sidebar, name, path)
            before = page.url
            fab(page).click()
            settle(page)
            panel = page.locator(".st-key-chat_panel")
            shown = panel.count() > 0 and panel.first.is_visible() and "AP Assistant" in panel.first.inner_text()
            check(f"the assistant opens on {name} without leaving it",
                  shown and page.url == before and page.get_by_role("heading", name=HEADINGS[path]).count() > 0)
            if path == "dashboard":
                reply = ask(page, "How much do I owe vendors?")
                check("with nothing processed the assistant says so", "No invoices have been processed" in reply)
            fab(page).click()
            settle(page)

        # One invoice, then a batch of three: results on the upload page, approve and post, timed.
        open_page(page, sidebar, "Upload Invoices", "upload")
        started = time.time()
        ok = upload(page, [samples[0]])
        body = page.locator("body").inner_text()
        check("a single upload is processed and shown on the upload page", ok and "$7,655.00" in body)
        page.get_by_role("button", name="View Details").first.click()
        # The checks are drawn last in the details panel: wait for them, not for its first lines.
        ok = wait_text(page, "Approval by AP Manager") and wait_text(page, "Vendor verified")
        body = page.locator("body").inner_text()
        check("view details shows the document, extraction, category and checks",
              ok and "Original document" in body and "Extracted and classified" in body and "Vendor verified" in body
              and "CTL-" not in body, text=body)
        page.get_by_role("button", name="Approve & Post").click()
        check("approve and post records the invoice", wait_text(page, "Invoice successfully recorded."))
        timing["upload_to_posted_seconds"] = round(time.time() - started, 1)
        page.screenshot(path=str(out / "2-posted.png"))
        page.get_by_role("button", name="View Accounting Records").click()
        ok = wait_text(page, "Debits equal credits", 60_000)
        body = page.locator("body").inner_text()
        check("the accounting records update and reconcile", ok and EMPTY_REPORTS not in body, text=body)
        text = open_page(page, sidebar, "Dashboard", "dashboard")
        check("the Dashboard shows the posted invoice: payable, balanced, its journal entry",
              "Balanced" in text and "HAL-24871" in text and "JE-S-" in text and "Reconciled" in text
              and text.count("$7,655.00") >= 3, text=text)
        open_page(page, sidebar, "Upload Invoices", "upload")
        ok = upload(page, [samples[1], samples[3], samples[4]])
        body = page.locator("body").inner_text()
        check("a batch of three is processed; the problems are flagged in plain English",
              ok and "Needs attention" in body and "CTL-" not in body, text=body)
        page.get_by_role("button", name="View Details").nth(1).click()
        ok = wait_text(page, "Price or quantity differs from the PO")
        check("posting is blocked for an invoice with a discrepancy",
              ok and page.get_by_role("button", name="Approve & Post").is_disabled())

        text = open_page(page, sidebar, "Invoice Records", "records")
        rows = page.get_by_role("button", name="View").count()
        check("two processing runs are two history rows, kept across page changes", rows == 2, f"{rows} rows")
        page.get_by_role("button", name="View").first.click()
        settle(page)
        text = page.locator("body").inner_text()
        check("view opens a batch inline", "KES-88317" in text and "BV-2610" in text, text=text)
        text = open_page(page, sidebar, "Dashboard", "dashboard")
        check("flagged and unposted invoices change no Dashboard balance", "KES-88317" not in text
              and "$7,655.00" in text and "$4,250.00" not in text, text=text)
        page.screenshot(path=str(out / "3-records.png"), full_page=True)
        check("no page shows the error boundary", ERROR_TEXT not in text)

        # The session lifecycle as a browser sees it.
        tab = context.new_page()
        start(tab, args.url)
        text = open_page(tab, tab.locator('[data-testid="stSidebar"]'), "Invoice Records", "records")
        check("a new tab starts an empty session", EMPTY_RECORDS in text)
        tab.close()
        other = browser.new_context(viewport={"width": 1280, "height": 900}).new_page()
        start(other, args.url)
        text = open_page(other, other.locator('[data-testid="stSidebar"]'), "Accounting & Reports", "reports")
        check("a second visitor starts empty", EMPTY_REPORTS in text)
        page.reload(wait_until="domcontentloaded")          # on the Dashboard, which showed the posted invoice
        ok = wait_text(page, "No transactions yet", 90_000)
        body = page.locator("body").inner_text()
        check("a reload starts an empty session", ok and set(AMOUNT.findall(body)) == {"$0.00"}, text=body)
        check("no JavaScript errors", not console_errors, "; ".join(console_errors[:3]))

        # A phone-sized screen.
        phone = browser.new_page(viewport={"width": 390, "height": 844})
        start(phone, args.url)
        wide = phone.evaluate("document.documentElement.scrollWidth - window.innerWidth")
        phone.screenshot(path=str(out / "4-mobile-dashboard.png"))
        fab(phone).click()
        settle(phone)
        chat_ok = phone.locator(".st-key-chat_panel").first.is_visible()
        phone.screenshot(path=str(out / "5-mobile-chat.png"))
        fab(phone).click()
        settle(phone)
        phone.get_by_role("button", name="Upload Invoices").click()
        phone.get_by_role("heading", name="AI Accounts Payable").wait_for(timeout=60_000)
        settle(phone)
        upload(phone, [samples[0]])
        wide_results = phone.evaluate("document.documentElement.scrollWidth - window.innerWidth")
        check("phone layout: the assistant opens and nothing scrolls sideways",
              chat_ok and wide <= 1 and wide_results <= 1, f"overflow {wide}px / {wide_results}px")
        browser.close()

    passed = sum(c["ok"] for c in checks)
    summary = {"url": args.url, "browser": args.browser, "at": time.strftime("%Y-%m-%dT%H:%M:%S"),
               "passed": passed, "total": len(checks), "checks": checks, "timing": timing,
               "timing_note": "a scripted browser's time on this machine, not a usability measurement"}
    (out / "smoke_result.json").write_bytes((json.dumps(summary, indent=1) + "\n").encode("utf-8"))
    print(f"\n{passed}/{len(checks)} checks passed · upload to posted {timing.get('upload_to_posted_seconds')} s")
    return 0 if passed == len(checks) else 1


if __name__ == "__main__":
    sys.exit(main())
