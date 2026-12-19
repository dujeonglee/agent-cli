"""`history` 도구의 세션 제목 — `history.jsonl` 을 읽는 인코딩 (2단계 과제 9).

`history.jsonl` 은 우리가 UTF-8 로 쓴다(`context.store.append_record` → `fsio.append_line`). 제목을 읽는 쪽이 인코딩을
적지 않으면 로캘의 인코딩으로 읽는다 — UTF-8 이 아닌 로캘(예: ko_KR.eucKR)에서는 한글 첫 질문이 깨지거나
`(no query)` 로 떨어졌다 — 그래서 언제나 UTF-8 로 읽는다.

로캘은 CI(Linux)에서 바꿀 수 없다 — C 로캘은 파이썬이 UTF-8 로 바꿔 버리고(PEP 538·540) 다른 로캘은 깔려 있지 않을 수
있다. 그래서 "인코딩을 적지 않은 읽기" 만 EUC-KR 로 읽게 `Path.read_text` 를 감싸 그 로캘을 흉내 낸다 — 인코딩을 적은
읽기는 그대로 지나간다.
"""

from __future__ import annotations

import pathlib

from agent_cli.context.store import append_record
from agent_cli.tools import history

QUESTION = "한글로 쓴 첫 질문"


def _session(tmp_path, monkeypatch):
    append_record(tmp_path / "history.jsonl", {"role": "user", "content": QUESTION})
    monkeypatch.setattr(history, "get_session_dir", lambda meta: tmp_path)


def _non_utf8_locale(monkeypatch):
    """인코딩을 적지 않은 `read_text` 는 EUC-KR 로 — UTF-8 이 아닌 로캘의 흉내."""
    real = pathlib.Path.read_text

    def read_text(self, encoding=None, errors=None, **kw):
        return real(self, encoding=encoding or "euc_kr", errors=errors, **kw)

    monkeypatch.setattr(pathlib.Path, "read_text", read_text)


def test_the_title_in_a_utf8_locale(tmp_path, monkeypatch):
    _session(tmp_path, monkeypatch)
    assert history._session_title(object()) == QUESTION


def test_the_title_in_a_non_utf8_locale_is_read_as_utf8(tmp_path, monkeypatch):
    _session(tmp_path, monkeypatch)
    _non_utf8_locale(monkeypatch)
    assert history._session_title(object()) == QUESTION
