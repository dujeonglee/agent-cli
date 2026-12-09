"""모델 탐지 뒤의 말 — 저장된 사실만 말한다 (A4).

- 탐지 결과를 ``models.json`` 에 실제로 썼을 때만 ``saved to <경로>``.
- ``models.json`` 을 못 읽으면 탐지(모델 호출)로 넘어가지 않고 그 사실로 끝난다(종료 2).
"""

from __future__ import annotations

import json

import pytest
import requests
import typer
from rich.console import Console

import agent_cli.dialects as _dialects
import agent_cli.main as m
from agent_cli import config, model_check
from agent_cli.providers import capabilities as _caps
from agent_cli.providers.capabilities import ModelCapabilities
from tests.endpoint_files import point_config

URL = "http://127.0.0.1:1/v1"
_DETECTED = ModelCapabilities(
    context_window=65536, max_output_tokens=8192, supports_thinking=False
)


@pytest.fixture
def out(monkeypatch, capsys):
    """부트의 콘솔과 렌더러(탐지 카드) 출력을 한 글로 — 줄바꿈은 지운다(카드는 터미널 폭에서 접힌다)."""
    con = Console(width=200, record=True, color_system=None)
    monkeypatch.setattr(m, "console", con)
    monkeypatch.setattr(m, "_prompt_model_capabilities", lambda model: None)
    return lambda: (con.export_text() + capsys.readouterr().out).replace("\n", "")


@pytest.fixture
def probes(monkeypatch):
    """런타임 탐지(모델 호출) 횟수 — 탐지는 늘 성공한다."""
    calls = []

    def _detect(*a, **k):
        calls.append(a)
        return _DETECTED

    monkeypatch.setattr(_caps, "_detect_runtime_capabilities", _detect)
    return calls


@pytest.fixture(autouse=True)
def _server_lists_the_model(monkeypatch):
    class _Resp:
        status_code = 200

        def json(self):
            return {"data": [{"id": "new-model"}]}

    monkeypatch.setattr(requests, "get", lambda *a, **k: _Resp())
    monkeypatch.delenv("AGENT_CLI_ENDPOINT", raising=False)
    monkeypatch.setattr(_dialects, "_override", None)
    model_check._cache.clear()
    yield
    model_check._cache.clear()


def _servers(monkeypatch, tmp_path, models_text: str | None):
    _cfg, mdl = point_config(
        monkeypatch,
        tmp_path,
        endpoints={"home": {"provider": "openai", "base_url": URL}},
        package=False,
    )
    if models_text is not None:
        mdl.write_text(models_text, encoding="utf-8")
        config.reload_registry()
    return mdl


def test_saved_detection_names_the_file(tmp_path, monkeypatch, out, probes):
    mdl = _servers(monkeypatch, tmp_path, None)
    m._setup_provider("openai", "new-model", URL, "", explicit=True)
    saved = json.loads(mdl.read_text())["endpoints"]["home"]["models"]
    assert "new-model" in saved
    assert f"saved to {mdl} (server 'home')" in out()


def test_unsaved_detection(tmp_path, monkeypatch, out, probes):
    """옛 모양 파일 — 읽히지만 쓰지 않는다(섞어 쓰지 않음)."""
    mdl = _servers(monkeypatch, tmp_path, json.dumps({"models": {}}))
    m._setup_provider("openai", "new-model", URL, "", explicit=True)
    assert "new-model" not in mdl.read_text()
    text = out()
    assert "Model Detected" in text
    assert "saved to" not in text


def test_unreadable_models_file_ends_the_boot(tmp_path, monkeypatch, out, probes):
    """있는데 못 읽는 models.json — config.json 과 같은 줄·종료 2, 탐지(모델 호출)로 가지 않는다."""
    mdl = _servers(monkeypatch, tmp_path, "{not json")
    with pytest.raises(typer.Exit) as ei:
        m._setup_provider("openai", "new-model", URL, "", explicit=True)
    assert ei.value.exit_code == 2
    assert probes == []
    text = out()
    assert f"Could not read config {mdl}: Expecting property name" in text
    assert "saved to" not in text


def test_no_server_selected_is_not_saved(tmp_path, monkeypatch, out, probes):
    """서버를 고르지 않은 실행(env 만) — 저장할 칸이 없다. 없는 models.json 은 첫 실행이라 통과."""
    _cfg, mdl = point_config(monkeypatch, tmp_path, package=False)
    monkeypatch.setenv("AGENT_CLI_BASE_URL", URL)
    monkeypatch.setenv("AGENT_CLI_API_KEY", "k")
    m._setup_provider("openai", "new-model", None, None, explicit=True)
    assert len(probes) == 1
    assert not mdl.exists()
    text = out()
    assert "Model Detected" in text
    assert "saved to" not in text
