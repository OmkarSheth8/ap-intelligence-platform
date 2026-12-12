"""Audit & Controls: the control catalog, results across documents, holds, the audit trail and risk indicators."""

from __future__ import annotations

import pandas as pd
import streamlit as st

from app import state, ui
from apfi.controls.catalog import CATALOG
from apfi.ui_support import format as fmt
from apfi.ui_support import queries

SYMBOL = {"pass": "✓ pass", "fail": "✗ fail", "review": "◐ review", "not_applicable": "– n/a"}
EFFECT = {"posting": "Blocks posting", "payment": "Blocks payment only", "posting_and_payment": "Blocks posting and payment",
          "review": "Flags for review", "routing": "Routes approval", "none": "Informational"}


def render() -> None:
    env = state.environment()
    ui.header("Audit & Controls", "Deterministic controls, their results, holds and the append-only audit trail")
    ui.notice(env.loaded.settings.app.demo_as_of)
    s = state.session()
    risk = s.risk_summary()
    with s.reader() as conn:
        ids, matrix = queries.control_matrix(conn)
        log = queries.audit_log(conn)
        holds = [dict(r) for r in conn.execute("SELECT * FROM holds ORDER BY hold_id DESC")]
    ui.kpis([
        ("Control failures", fmt.count(sum(r["documents"] for r in risk["by_control"] if r["outcome"] == "fail")),
         "across this session's latest validations", "bad"),
        ("Active holds", fmt.count(sum(h["documents"] for h in risk["active_holds"])), "posting and payment", "warn"),
        ("Payment-detail changes", fmt.count(risk["payment_change_requests"]), "verified by Treasury before payment", ""),
        ("Duplicates stopped", fmt.count(risk["duplicates_stopped"]), "rejected, never posted or paid", "good"),
    ])
    tabs = st.tabs(["Control catalog", "Results by document", "Holds", "Audit trail"])
    with tabs[0]:
        st.dataframe(pd.DataFrame([{"Control": c.control_id, "Name": c.name, "What it checks": c.description,
                                    "Effect": EFFECT.get(c.effect, c.effect), "Severity": c.severity,
                                    "Policy": c.policy_ref, "Route": ui.role_label(c.route) if c.route else ""}
                                   for c in CATALOG.values()]), hide_index=True, width="stretch", height=560)
        st.caption("Controls are fixed rules over the verified document facts and the ledger. The AI never decides "
                   "an outcome; a control that depends on another's failure reports 'not applicable' so a root cause "
                   "is reported once.")
    with tabs[1]:
        if not matrix:
            ui.empty("No validations yet in this session.")
        else:
            st.dataframe(pd.DataFrame([{"Document": m["doc_id"], **{i: SYMBOL.get(m.get(i, ""), "") for i in ids}}
                                       for m in matrix]), hide_index=True, width="stretch")
    with tabs[2]:
        if not holds:
            st.caption("No holds in this session.")
        else:
            st.dataframe(pd.DataFrame([{"Document": h["doc_id"], "Kind": h["kind"], "Control": h["control_id"],
                                        "Status": h["status"], "Reason": h["reason"], "Placed": fmt.when(h["placed_at"]),
                                        "Released by": (f"{ui.role_label(h['released_by_role'])} · {h['released_by_name']}"
                                                        if h["released_by_role"] else ""),
                                        "Release reason": h["release_reason"] or ""} for h in holds]),
                         hide_index=True, width="stretch")
            st.caption("A posting hold stops approval and posting; a payment hold stops payment only. They are "
                       "separate records and are released differently (revalidation vs Treasury).")
    with tabs[3]:
        if not log:
            st.caption("No actions yet in this session.")
        else:
            st.dataframe(pd.DataFrame([{"When": fmt.when(a["at"]), "Who": f"{ui.role_label(a['actor_role'])} · "
                                        f"{a['actor_name']}", "Action": a["action"], "Entity": a["entity"],
                                        "ID": a["entity_id"],
                                        "Detail": ", ".join(f"{k}: {v}" for k, v in a["detail"].items()
                                                            if v not in (None, "", [], {}))[:240]} for a in log]),
                         hide_index=True, width="stretch", height=480)
            st.caption("The audit log is append-only: the database refuses any change or deletion.")
