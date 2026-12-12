"""Ground truth is test data, never runtime data (no original test in this form).

Nothing in ``src/``, ``app/`` (when present) or ``config/`` may reference ``evaluation/ground_truth`` or the
string ``ground_truth``: only ``tools/`` and ``tests/`` read it.
"""

from __future__ import annotations

import re
from pathlib import Path

RUNTIME_FOLDERS = ("src", "app", "config")
RUNTIME_FILES = ("streamlit_app.py",)
#: ground_truth, ground-truth, "ground truth" and GroundTruth spellings, in any case.
REFERENCE = re.compile(rb"ground[\s_\-]?truth", re.IGNORECASE)
SKIPPED_DIRS = {"__pycache__"}


def runtime_files(root: Path) -> list[Path]:
    files = [root / name for name in RUNTIME_FILES if (root / name).is_file()]
    for folder in RUNTIME_FOLDERS:
        base = root / folder
        if base.is_dir():
            files += [p for p in sorted(base.rglob("*"))
                      if p.is_file() and not SKIPPED_DIRS & set(p.relative_to(root).parts)]
    return files


def references(files: list[Path], root: Path) -> list[str]:
    found = []
    for path in files:
        data = path.read_bytes()
        for match in REFERENCE.finditer(data):
            line = data.count(b"\n", 0, match.start()) + 1
            found.append(f"{path.relative_to(root).as_posix()}:{line}: {match.group(0).decode(errors='replace')}")
    return found


def test_no_runtime_file_references_ground_truth(root):
    files = runtime_files(root)
    scanned = {p.relative_to(root).parts[0] for p in files}
    assert {"src", "config"} <= scanned and len(files) > 20                     # the scan is not vacuous
    assert any(p.suffix == ".py" for p in files) and any(p.suffix in (".yaml", ".yml") for p in files)
    assert references(files, root) == []


def test_the_scan_finds_a_planted_reference(tmp_path):
    (tmp_path / "src" / "pkg").mkdir(parents=True)
    (tmp_path / "config").mkdir()
    (tmp_path / "src" / "pkg" / "clean.py").write_text("VALUE = 1\n", encoding="utf-8")
    (tmp_path / "src" / "pkg" / "leak.py").write_text('PATH = "evaluation/ground_truth/inv.json"\n',
                                                      encoding="utf-8")
    (tmp_path / "config" / "x.yaml").write_text("answers: Ground-Truth\n", encoding="utf-8")
    (tmp_path / "src" / "pkg" / "__pycache__").mkdir()
    (tmp_path / "src" / "pkg" / "__pycache__" / "leak.pyc").write_bytes(b"ground_truth")   # compiled: skipped
    found = references(runtime_files(tmp_path), tmp_path)
    assert sorted(found) == ["config/x.yaml:1: Ground-Truth", "src/pkg/leak.py:1: ground_truth"]
