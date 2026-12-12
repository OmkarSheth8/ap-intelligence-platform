"""Measure the public deployment's spending and isolation safeguards locally. Sends nothing; costs nothing.

    python tools/verify_public_safety.py

1. Concurrency: many threads and two processes reserve against the daily cap at once; the cap holds.
2. Restart on the same host: a new process reading the same ledger sees the day's spend.
3. Lost temporary storage (a hosting container replaced): the daily ledger starts empty. This is the limit
   of an in-app cap, and why the provider-side hard limit is required for public live AI.
4. Exhaustion: with the daily cap used up, the assistant answers offline and no request is attempted.
5. Isolation and cleanup: two visitors get different workspaces; an idle one is swept.
"""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import threading
import time
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from apfi.security.spend import SpendGuard  # noqa: E402

CAP, WORST, ACTUAL = Decimal("1.00"), Decimal("0.05"), Decimal("0.04")

CHILD = """
import sys; sys.path.insert(0, sys.argv[1])
from decimal import Decimal
from apfi.security.spend import SpendGuard
g = SpendGuard(sys.argv[2], Decimal("1.00"), period="daily")
n = 0
for _ in range(30):
    r = g.reserve(Decimal("0.05"), "child")
    if r is not None:
        g.settle(r, Decimal("0.04")); n += 1
print(n)
"""


def main() -> int:
    results = {}
    with tempfile.TemporaryDirectory(prefix="apfi-safety-") as tmp:
        base = Path(tmp)
        # 1. threads and processes against one ledger
        ledger = base / "public_spend.db"
        guard = SpendGuard(ledger, CAP, period="daily", label="public daily AI spend")
        granted, lock = [], threading.Lock()

        def worker():
            r = guard.reserve(WORST, "thread")
            if r is not None:
                time.sleep(0.01)
                guard.settle(r, ACTUAL)
                with lock:
                    granted.append(1)

        threads = [threading.Thread(target=worker) for _ in range(64)]
        procs = [subprocess.Popen([sys.executable, "-c", CHILD, str(ROOT / "src"), str(ledger)],
                                  stdout=subprocess.PIPE, text=True) for _ in range(2)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        child_calls = sum(int(p.communicate()[0].strip()) for p in procs)
        status = guard.status()
        results["concurrency"] = {
            "threads": 64, "processes": 2, "calls_granted": len(granted) + child_calls,
            "settled_usd": str(status.settled), "cap_usd": str(CAP),
            "holds": status.settled <= CAP and status.reserved == 0}
        # 2. a restart on the same host reads the same ledger
        again = SpendGuard(ledger, CAP, period="daily")
        results["restart_same_storage"] = {"settled_usd_seen": str(again.status().settled),
                                           "holds": again.status().settled == status.settled}
        # 3. replaced container: a new, empty temporary folder
        fresh = SpendGuard(base / "new-container" / "public_spend.db", CAP, period="daily")
        results["storage_lost"] = {"settled_usd_seen": str(fresh.status().settled),
                                   "note": "the in-app daily cap starts again; only the provider-side hard limit "
                                           "bounds total spend across container replacements"}
        # 4. exhaustion: the assistant answers offline without attempting a call
        results["exhaustion"] = exhaustion(base)
        # 5. isolation and cleanup
        results["isolation_and_cleanup"] = isolation(base)
    ok = all(v.get("holds", True) for v in results.values())
    print(json.dumps(results, indent=1))
    print("all safeguards held" if ok else "A SAFEGUARD FAILED")
    return 0 if ok else 1


def exhaustion(base: Path) -> dict:
    from apfi.assistant.index import load_index
    from apfi.assistant.service import Assistant
    from apfi.services import Environment, Session

    class Provider:                     # records any attempt; must never be called
        calls = 0

        def structured(self, **kwargs):
            Provider.calls += 1
            raise AssertionError("a request was attempted past the cap")

    env = Environment.load(ROOT, template_cache=base / "templates")
    full = SpendGuard(base / "full.db", Decimal("0.01"), period="daily")
    r = full.reserve(Decimal("0.01"), "fill")
    full.settle(r, Decimal("0.01"))
    assistant = Assistant(env.loaded, load_index(env.loaded), as_of=env.as_of, provider=Provider(), guard=full)
    session = Session.start(env, base=base / "sessions")
    with session.reader() as conn:
        answer = assistant.ask("What is the policy on duplicate invoices?", conn, live=True)
    session.end()
    return {"answer_mode": answer.mode, "requests_attempted": Provider.calls,
            "holds": answer.mode == "offline" and Provider.calls == 0}


def isolation(base: Path) -> dict:
    from apfi.db.workspace import sweep
    from apfi.services import Environment, Session

    env = Environment.load(ROOT, template_cache=base / "templates")
    a = Session.start(env, base=base / "visitors")
    b = Session.start(env, base=base / "visitors")
    distinct = a.workspace.root != b.workspace.root and a.workspace.session_id != b.workspace.session_id
    (a.workspace.root / ".last_used").write_text(str(time.time() - 3 * 3600), encoding="utf-8")
    removed = sweep(base / "visitors", ttl_minutes=120)
    return {"distinct_workspaces": distinct, "idle_swept": removed, "active_kept": b.workspace.root.exists(),
            "holds": distinct and removed == 1 and b.workspace.root.exists()}


if __name__ == "__main__":
    sys.exit(main())
