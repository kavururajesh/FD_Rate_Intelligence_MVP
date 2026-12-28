import os
import sys
from pathlib import Path

os.environ["LLM_MODE"] = "offline"
os.environ.setdefault("BROWSER_CHANNEL", "msedge")  # tries installed Edge first, then bundled Chromium
os.environ["SOURCE_MODE"] = "local"
os.environ["AUTO_PUBLISH_FLAGGED"] = "false"  # tests exercise the review gate; unattended mode is tested explicitly
os.environ["SNAPSHOT_RETENTION_DAYS"] = "0"  # fixtures use fixed December 2026 dates: retention is tested explicitly, never by the calendar
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytest


@pytest.fixture()
def store(tmp_path):
    from src.memory.store import Store

    return Store(tmp_path / "t.db")


@pytest.fixture(scope="session")
def fixture_site():
    from src.localsite import fixture_server

    fixture_server.set_drift(False)
    return fixture_server.start()


@pytest.fixture()
def browser():
    from src.tools.browser import BrowserManager, BrowserUnavailable

    b = BrowserManager()
    try:
        b._start()
    except BrowserUnavailable:
        pytest.skip("no browser available")
    yield b
    b.close()


@pytest.fixture()
def files(tmp_path):
    from src.datastore.files import DatasetFiles

    return DatasetFiles(tmp_path / "current", tmp_path / "staging")
