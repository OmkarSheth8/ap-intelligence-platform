"""Entry point (Streamlit Community Cloud runs this file): ``streamlit run streamlit_app.py``."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
for folder in (ROOT / "src", ROOT):
    if str(folder) not in sys.path:
        sys.path.insert(0, str(folder))

from app.main import run  # noqa: E402

run()
