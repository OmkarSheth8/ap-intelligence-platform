"""Evaluation & System Performance: measured results only, each with its date, mode and method."""

from __future__ import annotations

import json
import statistics
from decimal import Decimal
from pathlib import Path

import pandas as pd
import streamlit as st

from app import state, ui
from apfi.ui_support import format as fmt
from apfi.ui_support import queries

MODE_LABEL = {"offline_replay": "Offline replay of recorded AI extractions (deterministic engine, no AI calls)",
              "recorded_live": "Live model outputs recorded on their stated date, scored by this run",
              "live": "Live AI calls made by this run (cost stated)", "deterministic": "Deterministic (no AI)",
              "offline_retrieval": "Lexical retrieval only, no AI calls"}


@st.cache_data(ttl=600, show_spinner=False)
def _results(folder: str) -> list[dict]:
    out = []
    for path in sorted(Path(folder).glob("*.json")):
        try:
            out.append(json.loads(path.read_text(encoding="utf-8")) | {"_file": path.name})
        except (OSError, ValueError):
            continue
    return out


@st.cache_data(ttl=600, show_spinner=False)
def _recorded(folder: str) -> dict:
    rows = []
    for path in sorted(Path(folder).glob("*.json")):
        try:
            d = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        usage = d.get("usage") or {}
        rows.append({"file": d.get("source_filename", ""), "model": d.get("model_reported", ""),
                     "latency_ms": d.get("latency_ms"), "cost": Decimal(str(d.get("cost_usd") or "0")),
                     "input": usage.get("input_tokens"), "output": usage.get("output_tokens"),
                     "at": d.get("created_at", "")[:10]})
    return {"rows": rows}


UNITS = {"usd": "USD", "s": "s", "ms": "ms"}
ACRONYMS = {"mrr@10": "MRR@10", "ai": "AI", "po": "PO", "je": "JE"}


def _label(key: str) -> str:
    """A metric key as a readable label: 'cost_usd_booked' -> 'Cost booked (USD)', 'median_latency_s' -> 'Median latency (s)'."""
    words = key.replace("_", " ").split()
    units = [UNITS[w] for w in words if w in UNITS]
    words = [ACRONYMS.get(w, w) for w in words if w not in UNITS]
    text = " ".join(words) or key
    text = text[:1].upper() + text[1:]
    return f"{text} ({units[0]})" if units else text


def _extra(r: dict) -> None:
    """Views reported beside the original metrics: never in their place."""
    after = r.get("after_correction") or {}
    if after.get("metrics"):
        st.markdown("**After the expected correction**")
        st.caption(ui.md(after.get("method", "")))
        cols = st.columns(min(len(after["metrics"]), 4))
        for i, (k, v) in enumerate(after["metrics"].items()):
            cols[i % len(cols)].metric(_label(k), _metric_value(v))
    reconciled = r.get("policy_reconciled") or {}
    if reconciled.get("all_checks"):
        st.markdown(ui.md(f"**Policy-reconciled view, reported separately:** {reconciled['all_checks']}"))
        st.caption(ui.md(reconciled.get("method", "")))
    if r.get("ranking"):
        st.markdown(ui.md(f"**Selected mode: {r.get('selected', '—')}**"))
        st.caption(ui.md(r.get("selection_rule", "")))
        rows = [{"Set and mode": name} | {_label(k): v for k, v in m.items()} for name, m in r["ranking"].items()]
        st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")
        answers = r.get("answers") or {}
        if answers and all(isinstance(v, dict) for v in answers.values()):
            st.markdown("**Live answers under each mode**")
            rows = [{"Set and mode": name} | {_label(k): v for k, v in m.items()} for name, m in answers.items()]
            st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")


def _metric_value(v) -> str:
    if isinstance(v, float) or (isinstance(v, str) and v.replace(".", "", 1).isdigit() and "." in v):
        return f"{float(v):.3f}"
    return str(v)


def render() -> None:
    env = state.environment()
    root = env.loaded.root
    ui.header("Evaluation & System Performance", "Measured results, with the method and date of every figure")
    ui.notice(env.loaded.settings.app.demo_as_of)
    st.caption("Nothing on this page is estimated or illustrative. Each figure comes from a dated evaluation run "
               "against expected outcomes that only the evaluation tools hold (the processing engine never reads "
               "them), or from this session's own records. "
               "Offline-replay results measure the deterministic engine over recorded AI output; they are labelled "
               "as such and are not presented as live-model accuracy.")
    tabs = st.tabs(["Evaluation results", "Recorded AI extractions", "This session's AI usage"])
    with tabs[0]:
        results = _results(str(root / "evaluation" / "results"))
        if not results:
            ui.empty("No evaluation has been run yet. Run `python tools/evaluate.py` to measure the system; the "
                     "results appear here with their date and method.", ":material/science:")
        for r in results:
            with st.container(border=True):
                st.markdown(ui.md(f"**{r.get('title', r['_file'])}**"))
                st.caption(ui.md(f"{MODE_LABEL.get(r.get('mode'), r.get('mode', ''))} · run "
                                 f"{r.get('run_at', '')[:16].replace('T', ' ')} · {r.get('method', '')}"))
                metrics = r.get("metrics") or {}
                if metrics:
                    cols = st.columns(min(len(metrics), 4))
                    for i, (k, v) in enumerate(metrics.items()):
                        cols[i % len(cols)].metric(_label(k), _metric_value(v))
                _extra(r)
                if r.get("details"):
                    with st.expander("Per-item results"):
                        st.dataframe(pd.DataFrame(r["details"]), hide_index=True, width="stretch")
                for note in r.get("notes", []):
                    st.caption(ui.md(f":material/info: {note}"))
    with tabs[1]:
        rec = _recorded(str(root / "data" / "extraction_cache"))["rows"]
        if not rec:
            ui.empty("No recorded extractions.")
        else:
            lat = [r["latency_ms"] for r in rec if r["latency_ms"]]
            ui.kpis([("Recorded extractions", fmt.count(len(rec)), "replayed for the samples and fixtures", ""),
                     ("Total cost", fmt.usd_cost(sum((r["cost"] for r in rec), Decimal("0"))), "one-time recording", ""),
                     ("Median latency", f"{statistics.median(lat) / 1000:.1f} s" if lat else "–", "per document", ""),
                     ("Models", ", ".join(sorted({r["model"] for r in rec})), "as reported by the API", "")])
            st.dataframe(pd.DataFrame([{"File": r["file"], "Model": r["model"], "Recorded": r["at"],
                                        "Input tokens": r["input"], "Output tokens": r["output"],
                                        "Latency (s)": round(r["latency_ms"] / 1000, 1) if r["latency_ms"] else None,
                                        "Cost": fmt.usd_cost(r["cost"])} for r in rec]),
                         hide_index=True, width="stretch")
            st.caption("The sample invoices replay these recorded responses, so the demo is free and repeatable. "
                       "Each recording is tied to the document hash, prompt version and schema; a change to any of "
                       "them invalidates it.")
    with tabs[2]:
        with state.session().reader() as conn:
            calls = queries.llm_usage(conn)
        usage = state.usage()
        st.caption("Session limits remaining: " + " · ".join(
            f"{k.replace('_', ' ')} {usage.remaining(k)}" for k in usage.limits))
        st.markdown("**Extraction calls** (recorded in the session ledger)")
        if not calls:
            st.caption("No live extraction calls in this session yet.")
        else:
            st.dataframe(pd.DataFrame([{"When": fmt.when(c["at"]), "Purpose": c["purpose"], "Model": c["model"],
                                        "Status": c["status"], "Attempts": c["attempts"],
                                        "Input tokens": c["input_tokens"], "Output tokens": c["output_tokens"],
                                        "Latency (s)": round(c["latency_ms"] / 1000, 1) if c["latency_ms"] else None,
                                        "Cost": fmt.usd_cost(Decimal(c["cost_usd"])) if c["cost_usd"] else "–"}
                                       for c in calls]), hide_index=True, width="stretch")

        st.markdown("**Assistant and explanation requests**")
        log = state.ai_log()
        if not log:
            st.caption("No live assistant or explanation requests in this session yet.")
        else:
            st.dataframe(pd.DataFrame([{"When": a["at"], "Purpose": a["purpose"], "Mode": a["mode"],
                                        "Cost booked": fmt.usd_cost(a["booked_usd"]) if a["booked_usd"] else "–"}
                                       for a in reversed(log)]), hide_index=True, width="stretch")
