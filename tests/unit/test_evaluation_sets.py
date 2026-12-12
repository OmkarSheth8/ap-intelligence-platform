"""Evaluation question sets are written before measurement and fingerprinted; they never change afterwards."""

from __future__ import annotations

import hashlib
from pathlib import Path

EVALUATION = Path(__file__).resolve().parents[2] / "evaluation"


def test_every_fingerprinted_question_set_is_unchanged():
    lines = (EVALUATION / "QUESTIONS.sha256").read_text(encoding="utf-8").split("\n")
    entries = [line.split(" *", 1) for line in lines if line.strip()]
    assert {name for _, name in entries} >= {"retrieval_questions.json", "assistant_questions.json",
                                             "retrieval_holdout.json", "retrieval_identifiers.json"}
    for digest, name in entries:
        assert hashlib.sha256((EVALUATION / name).read_bytes()).hexdigest() == digest, name


def test_every_question_set_in_the_folder_is_fingerprinted():
    listed = {line.split(" *", 1)[1] for line in (EVALUATION / "QUESTIONS.sha256").read_text(encoding="utf-8").split("\n")
              if line.strip()}
    sets = {p.name for p in EVALUATION.glob("*.json") if "question" in p.name or p.name.startswith("retrieval_")}
    assert sets <= listed
