"""Shared fixtures. Tests never reach the network and never change the project's own data.

- ``_no_network_credentials`` (autouse): no API key is visible (the environment variable is removed and the
  .env path points to a file that does not exist), the development spend ledger is unset, and constructing a
  real OpenAI client raises. Tests inject fake clients instead. Never weaken this fixture.
- The session fails if any protected project file (config, data, prompts, evaluation) changed during the run:
  tests write only to their temporary folders.
"""

from __future__ import annotations

import hashlib
from pathlib import Path

import pytest

from apfi.settings import LoadedSettings, load_settings, project_root

PROTECTED = ("config", "data", "prompts", "evaluation")
_BEFORE = pytest.StashKey[dict]()


def _fingerprint(root: Path) -> dict[str, str]:
    result = {}
    for folder in PROTECTED:
        base = root / folder
        if not base.exists():
            continue
        for path in sorted(base.rglob("*")):
            if path.is_file():
                result[path.relative_to(root).as_posix()] = hashlib.sha256(path.read_bytes()).hexdigest()
    return result


def pytest_sessionstart(session: pytest.Session) -> None:
    session.config.stash[_BEFORE] = _fingerprint(project_root())


def pytest_sessionfinish(session: pytest.Session, exitstatus: int) -> None:
    before = session.config.stash.get(_BEFORE, None)
    if before is None:
        return
    after = _fingerprint(project_root())
    changed = sorted(k for k in before.keys() | after.keys() if before.get(k) != after.get(k))
    if changed:
        message = ("TEST ISOLATION FAILURE: protected project files changed during this test run:\n  "
                   + "\n  ".join(changed))
        reporter = session.config.pluginmanager.get_plugin("terminalreporter")
        if reporter is not None:
            reporter.write_line(message, red=True, bold=True)
        else:
            print(message)
        session.exitstatus = pytest.ExitCode.TESTS_FAILED


@pytest.fixture(autouse=True)
def _no_network_credentials(monkeypatch: pytest.MonkeyPatch, tmp_path_factory: pytest.TempPathFactory) -> None:
    """Make accidental API calls impossible."""
    import openai

    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("APFI_DEV_SPEND_LEDGER", raising=False)
    monkeypatch.setenv("APFI_DOTENV_PATH", str(tmp_path_factory.getbasetemp() / "no-such-dotenv"))

    def _network_blocked(*args, **kwargs):
        raise RuntimeError("Network access is disabled in tests; inject a fake client")

    monkeypatch.setattr(openai, "OpenAI", _network_blocked)


@pytest.fixture(scope="session")
def root() -> Path:
    return project_root()


@pytest.fixture(scope="session")
def settings(root: Path) -> LoadedSettings:
    return load_settings(root)


@pytest.fixture(scope="session")
def template_db(tmp_path_factory: pytest.TempPathFactory, root: Path) -> Path:
    """The seeded ledger, built once per test session from data/company through the database's own rules."""
    from apfi.db.seed import build_template

    path = tmp_path_factory.mktemp("template") / "template.db"
    build_template(root / "data" / "company", path)
    return path


@pytest.fixture
def ledger_path(template_db: Path, tmp_path: Path) -> Path:
    """A private copy of the seeded ledger for one test."""
    import shutil

    target = tmp_path / "ledger.db"
    shutil.copyfile(template_db, target)
    return target


@pytest.fixture
def conn(ledger_path: Path):
    from apfi.db.connection import connect

    connection = connect(ledger_path)
    yield connection
    connection.close()


@pytest.fixture(scope="session")
def environment(root: Path, tmp_path_factory: pytest.TempPathFactory):
    """The application environment (settings, policy, recorded extractions, seeded template in a temp folder)."""
    from apfi.services import Environment

    return Environment.load(root, template_cache=tmp_path_factory.mktemp("templates"))


@pytest.fixture(scope="session")
def processed_session(environment, tmp_path_factory: pytest.TempPathFactory):
    """One session with the eight samples processed from their recordings. Read it only; never change it."""
    from apfi.accounting.journal import Actor
    from apfi.services import Session

    session = Session.start(environment, base=tmp_path_factory.mktemp("sessions"))
    session.process_samples(actor=Actor("ap_clerk", "Jordan Ellis"))
    yield session
    session.end()
