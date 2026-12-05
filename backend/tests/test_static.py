from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from printos.app import create_app
from printos.config import Settings
from printos.store import MemoryStore

from .fakes import RecordingMailer, ScriptedPrinter

FRONTEND = Path(__file__).resolve().parents[2] / "frontend"


@pytest.fixture
def ui(clock):
    app = create_app(Settings(static_dir=str(FRONTEND)), store=MemoryStore(clock),
                     printer=ScriptedPrinter(), mailer=RecordingMailer(), clock=clock,
                     network_name=lambda: None)
    return TestClient(app)


def test_index_is_served(ui):
    resp = ui.get("/")
    assert resp.status_code == 200
    assert 'id="app"' in resp.text
    assert 'src="app.js"' in resp.text


def test_app_script_is_served(ui):
    resp = ui.get("/app.js")
    assert resp.status_code == 200
    assert "javascript" in resp.headers["content-type"]


def test_csp_allows_scripts_only_from_this_server(ui):
    csp = ui.get("/").headers["content-security-policy"]
    assert "script-src 'self';" in csp
    assert "unsafe-inline" in csp  # styles only
    assert "script-src 'self' 'unsafe-inline'" not in csp
