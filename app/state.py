"""Per-process resources and per-visitor state.

- Process-wide (``st.cache_resource``): the environment (settings, policy, recordings, seeded template), the
  knowledge index, the AI runtime (provider and embedder when a key is configured and live AI is enabled; rebuilt
  when the secrets that decide it change, see ``runtime_inputs``), the
  daily public spending guard and the requests-per-minute limiter. None of these holds visitor data.
- Per visitor (``st.session_state``): the visitor's own workspace (a private ledger copied from the reference-only
  template, so it starts with no invoices, entries or balances, and an upload folder, named by a random ID that
  never appears in a URL), the usage counters, the processing history and the chat. A new browser session (a
  refresh, a new tab, another visitor) starts a new, empty workspace; an abandoned one is removed by the idle
  sweep once it has been unused for the configured time.
"""

from __future__ import annotations

import hashlib
import logging
import os
import threading
import time
from dataclasses import dataclass

import streamlit as st

from apfi.accounting.journal import Actor
from apfi.assistant.index import KnowledgeIndex, load_index
from apfi.assistant.service import Assistant
from apfi.db import workspace as ws
from apfi.providers.openai_responses import (
    DOTENV_OVERRIDE_VAR, OpenAIEmbeddings, OpenAIResponsesProvider, credential_status, dotenv_path, make_client,
)
from apfi.security.limits import RateLimiter, SessionUsage
from apfi.security.spend import GuardChain, SpendGuard
from apfi.services import Environment, Session, app_guard, operator_opt_in
from apfi.ui_support import queries
from apfi.workflow.lifecycle import APPROVE_PERMISSIONS, AUTHORITY

log = logging.getLogger("apfi.app")
_SWEEP_LOCK = threading.Lock()


@st.cache_resource(show_spinner="Preparing the demo company…")
def environment() -> Environment:
    return Environment.load()


@st.cache_resource(show_spinner=False)
def company() -> dict:
    import json

    loaded = environment().loaded
    return json.loads(loaded.path(loaded.settings.app.company_file).read_text(encoding="utf-8"))


@st.cache_resource(show_spinner=False)
def knowledge() -> KnowledgeIndex:
    return load_index(environment().loaded)


@dataclass
class AIRuntime:
    provider: OpenAIResponsesProvider | None        # the reasoning model (assistant, explanations)
    extraction: OpenAIResponsesProvider | None      # the extraction model (uploads)
    embedder: OpenAIEmbeddings | None
    guard: SpendGuard | GuardChain
    limiter: RateLimiter
    why: str                         # why live AI is on or off at start (never contains the key)

    @property
    def blocked(self) -> str | None:
        """Set once the AI provider reported its spending limit or credit exhausted: live AI is then off."""
        return next((p.blocked for p in (self.provider, self.extraction, self.embedder) if p and p.blocked), None)

    @property
    def live(self) -> bool:
        return self.provider is not None and not self.blocked

    @property
    def reason(self) -> str:
        return self.blocked or self.why


def runtime_inputs() -> str:
    """A fingerprint of everything that decides whether live AI runs: the API key (hashed here, never kept), the
    operator's opt-in, the stated provider-side limit, the development ledger and the local key file.

    Streamlit updates the environment when the app's secrets change, without restarting the process. The runtime is
    cached per fingerprint, so adding the key, switching live AI off (``APFI_LIVE_AI = "off"``) or replacing the key
    takes effect at the next interaction instead of at the next reboot. With unchanged inputs the same runtime is
    kept, so a provider that reported its spending limit stays blocked."""
    loaded = environment().loaded
    s = loaded.settings
    digest = hashlib.sha256()
    for name in (s.ai.api_key_env_var, s.public.opt_in_env_var, s.public.provider_limit_env_var,
                 s.development.spend_ledger_env_var, DOTENV_OVERRIDE_VAR):
        digest.update(f"{name}={os.environ.get(name, '')}\0".encode("utf-8"))
    try:
        digest.update(str(dotenv_path(loaded.root).stat().st_mtime_ns).encode("ascii"))
    except OSError:
        pass
    return digest.hexdigest()


@st.cache_resource(show_spinner=False)
def _limiter() -> RateLimiter:
    """The requests-per-minute limiter of this process (kept when the runtime is rebuilt)."""
    return RateLimiter(environment().loaded.settings.public.max_ai_requests_per_minute)


def ai_runtime() -> AIRuntime:
    return _ai_runtime(runtime_inputs())


@st.cache_resource(show_spinner=False, max_entries=2)
def _ai_runtime(inputs: str) -> AIRuntime:
    loaded = environment().loaded
    s = loaded.settings
    guard = app_guard(loaded, os.environ)
    limiter = _limiter()
    if not s.public.live_ai_enabled:
        return AIRuntime(None, None, None, guard, limiter, "live AI is switched off in the configuration")
    status = credential_status(s.ai.api_key_env_var, dotenv_path(loaded.root))
    if not status.present:
        return AIRuntime(None, None, None, guard, limiter, "no API key is configured")
    opted_in, opt_note = operator_opt_in(s.public, os.environ)
    if not opted_in:
        return AIRuntime(None, None, None, guard, limiter, opt_note)
    if guard.status().problem:
        return AIRuntime(None, None, None, guard, limiter,
                         f"the spending guard is not available ({guard.status().problem})")
    client = make_client(s.ai, dotenv_path(loaded.root))
    return AIRuntime(OpenAIResponsesProvider(s.ai, s.ai.models.reasoning, client=client),
                     OpenAIResponsesProvider(s.ai, s.ai.models.extraction, client=client),
                     OpenAIEmbeddings(s.ai, s.ai.models.embedding, client=client), guard, limiter,
                     f"live AI is available within the daily and per-session limits; {opt_note}")


def assistant() -> Assistant:
    return _assistant(runtime_inputs())


@st.cache_resource(show_spinner=False, max_entries=2)
def _assistant(inputs: str) -> Assistant:
    env, rt = environment(), _ai_runtime(inputs)
    return Assistant(env.loaded, knowledge(), as_of=env.as_of, provider=rt.provider, embedder=rt.embedder,
                     guard=rt.guard)


@st.cache_resource(show_spinner=False)
def _sweep_clock() -> dict:
    return {"last": 0.0}


def _sweep() -> None:
    """Remove idle workspaces at most every ten minutes per process."""
    clock = _sweep_clock()
    with _SWEEP_LOCK:
        if time.time() - clock["last"] < 600:
            return
        clock["last"] = time.time()
    try:
        removed = ws.sweep(ttl_minutes=environment().loaded.settings.public.workspace_ttl_minutes)
        if removed:
            log.info("removed %d idle workspace(s)", removed)
    except OSError:
        log.warning("workspace sweep failed", exc_info=True)


# ------------------------------------------------------------------------------------------- the visitor


# What the pages keep about the visitor's workspace: batch history, the assistant conversation, the open
# invoice and batch, explanations. All of it describes the old books, so it goes when they do.
_WORKSPACE_STATE = ("batches", "chat", "chat_open", "detail_doc", "open_batch")


def _forget() -> None:
    """The workspace was swept (idle too long) or is otherwise gone: start the new one from an empty page state."""
    log.info("workspace no longer available; starting a new, empty session")
    for key in list(st.session_state.keys()):
        if key in _WORKSPACE_STATE or str(key).endswith("_answer"):
            del st.session_state[key]


def session() -> Session:
    env = environment()
    current = None
    sid = st.session_state.get("apfi_session_id")
    if sid:
        current = Session.resume(env, sid)
    if current is None:
        if sid:
            _forget()
        _sweep()
        current = Session.start(env)
        st.session_state["apfi_session_id"] = current.session_id
        st.session_state.pop("apfi_usage", None)
    cache = st.session_state.get("apfi_extraction_cache")
    if cache is not None:
        current.session_cache = cache
    else:
        st.session_state["apfi_extraction_cache"] = current.session_cache
    return current


def usage() -> SessionUsage:
    if "apfi_usage" not in st.session_state:
        p = environment().loaded.settings.public
        st.session_state["apfi_usage"] = SessionUsage(p.session_limits.model_dump(), p.min_seconds_between_ai_requests)
    return st.session_state["apfi_usage"]


def log_ai(purpose: str, answer) -> None:
    """Remember a live assistant or explanation request for the Evaluation page (these use a read-only connection,
    so they are not in the session ledger's llm_calls)."""
    if answer.mode != "live" and not answer.booked_usd:
        return
    log = st.session_state.setdefault("apfi_ai_log", [])
    log.append({"at": time.strftime("%Y-%m-%d %H:%M:%S"), "purpose": purpose, "mode": answer.mode,
                "booked_usd": answer.booked_usd})
    del log[:-50]


def ai_log() -> list[dict]:
    return list(st.session_state.get("apfi_ai_log", []))


def personas() -> list[dict]:
    with session().reader() as conn:
        return queries.personas(conn)


# ------------------------------------------------------------------- the simulated people behind each action
# There is no login: each action is taken by the simulated person whose role may take it, and the workflow
# checks that role's permission, approval limit and segregation of duties again underneath (a refusal is shown).

def person(role: str) -> dict:
    return next(p for p in personas() if p["role"] == role)


def actor_for(role: str) -> Actor:
    p = person(role)
    return Actor(p["role"], p["name"])


def clerk() -> Actor:
    """Uploads, processing, corrections, review requests and rejections are the AP Clerk's work."""
    return actor_for("ap_clerk")


def approver_for(doc: dict) -> dict | None:
    """The first person, in the order of the approval matrix, with the authority and the limit for this invoice."""
    required = doc.get("approver")
    if not required:
        return None
    by_role = {p["role"]: p for p in personas()}
    for role in AUTHORITY.get(required, (required,)):
        p = by_role.get(role)
        if p is None or APPROVE_PERMISSIONS.get(role, "approve") not in p["permissions"]:
            continue
        if p["limit"] is None or (doc.get("total") is not None and abs(doc["total"]) <= p["limit"]):
            return p
    return None


def poster_for(approver_role: str | None) -> dict | None:
    """Someone allowed to post, other than the approver where possible."""
    allowed = [p for p in personas() if "post" in p["permissions"]]
    others = [p for p in allowed if p["role"] != approver_role]
    return (others or allowed or [None])[0]


def holder_of(permission: str) -> dict | None:
    return next((p for p in personas() if permission in p["permissions"]), None)


def plain_reason(why: str) -> str:
    """Why live AI is unavailable, in plain words, by cause (never a secret or a variable's value)."""
    text = (why or "").lower()
    if "no api key" in text:
        return "No API key is configured for this server (missing credentials)."
    if "switched off in the configuration" in text:
        return "Live AI is switched off in this server's configuration."
    if "not switched on" in text or "hard limit" in text:
        return "Live AI has not been enabled by this server's operator."
    if "spending guard is not available" in text:
        return "The spending safeguard is not available, so no AI request is sent."
    if "spending limit" in text or "budget" in text or "credit" in text or "billing" in text:
        return "The AI spending limit has been reached."
    if "per session" in text or "limit" in text:
        return "This session's limit on AI requests has been reached."
    if "wait" in text:
        return "Please wait a few seconds between AI requests."
    if "busy" in text:
        return "The AI service is busy; try again in a minute."
    return "The AI service is not available right now."


def live_check(kind: str, n: int = 1, *, take_slot: bool = True) -> tuple[bool, str]:
    """May this visitor make ``n`` live AI requests of this kind now? (Never raises; the answer says why not.)
    ``take_slot`` uses one of the process's per-minute request slots; a preview (nothing sent) passes False."""
    rt = ai_runtime()
    if not rt.live:
        return False, rt.reason
    problem = usage().check(kind, n)
    if problem:
        return False, problem
    status = rt.guard.status()
    if status.problem or status.remaining <= 0:
        return False, "the AI spending limit has been reached"
    if take_slot and not rt.limiter.acquire():
        return False, "the demo is busy; try again in a minute"
    return True, "live"
