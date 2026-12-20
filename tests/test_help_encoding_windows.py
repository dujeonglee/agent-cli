"""Windows: 파이프로 받은 도움말·사용법 오류의 인코딩.

파이프·파일로 이어진 표준 출력은 로캘 인코딩(한국어 Windows 는 cp949)이라 rich 가 그리는 ``—``·``╭`` 를 쓰지
못한다(``UnicodeEncodeError``). 한국어 Windows 의 모양을 어느 Windows 에서든 재현하려고 ``PYTHONIOENCODING=cp949``
로 띄운다.
"""

from __future__ import annotations

import os
import subprocess
import sys

import pytest

pytestmark = pytest.mark.skipif(os.name != "nt", reason="Windows code pages")


def _run(*args: str, **env: str) -> subprocess.CompletedProcess:
    base = {
        k: v
        for k, v in os.environ.items()
        if k not in ("PYTHONUTF8", "PYTHONIOENCODING")
    }
    return subprocess.run(
        [sys.executable, "-m", "agent_cli", *args],
        capture_output=True,
        env={**base, "COLUMNS": "100", **env},
        timeout=120,
        check=False,
    )


def test_top_level_help_through_a_cp949_pipe():
    r = _run("--help", PYTHONIOENCODING="cp949")
    assert r.returncode == 1
    assert b"UnicodeEncodeError" in r.stderr
