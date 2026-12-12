"""The command line: free commands send nothing; the paid command refuses without explicit authorization."""

from __future__ import annotations

import pytest

from apfi.cli import main


def test_doctor_reports_the_key_only_as_absent(capsys):
    assert main(["doctor"]) == 0
    out = capsys.readouterr().out
    assert "is not configured" in out and "sk-" not in out
    assert "no spending ledger is configured" in out


def test_plan_estimates_without_sending_anything(capsys, root):
    assert main(["plan", "--input", str(root / "data" / "samples")]) == 0
    out = capsys.readouterr().out
    assert "nothing was sent" in out and "0 paid call(s)" in out        # every sample is recorded


def test_plan_takes_more_files_than_one_batch_and_skips_non_documents(capsys, root):
    assert main(["plan", "--input", str(root / "data" / "samples"), str(root / "evaluation" / "fixtures")]) == 0
    out = capsys.readouterr().out
    assert "catalog.json" not in out and out.count("\n") == 8 + 11 + 1


def test_record_refuses_without_allow_api(root):
    with pytest.raises(SystemExit, match="--allow-api"):
        main(["record", "--input", str(root / "data" / "samples"), "--budget-usd", "0.10"])


@pytest.mark.parametrize("budget", ["0", "-1", "abc", "1e3", "NaN"])
def test_record_refuses_an_invalid_budget(root, budget):
    with pytest.raises(SystemExit, match="budget"):
        main(["record", "--input", str(root / "data" / "samples"), "--allow-api", "--budget-usd", budget])


def test_record_refuses_without_a_key(root):
    with pytest.raises(SystemExit, match="no API key"):
        main(["record", "--input", str(root / "data" / "samples"), "--allow-api", "--budget-usd", "0.10"])


def test_process_runs_in_a_temporary_session_and_reconciles(capsys, root, monkeypatch, tmp_path):
    monkeypatch.setattr("apfi.db.workspace.default_base", lambda: tmp_path / "sessions")
    monkeypatch.setattr("tempfile.tempdir", str(tmp_path))
    assert main(["process"]) == 0
    out = capsys.readouterr().out
    assert out.count("reconciliation") == 4 and "DIFFERENCE" not in out
    assert not any((tmp_path / "sessions").iterdir())                    # the workspace is removed afterwards


def test_spend_without_a_ledger_reports_the_problem(capsys):
    assert main(["spend"]) == 1
    assert "no spending ledger" in capsys.readouterr().out
