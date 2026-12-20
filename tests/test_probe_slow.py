"""임시 탐침 — Windows 러너에서 색인 빌드가 느린 자리를 잰다. 머지하지 않는다."""

from __future__ import annotations

import os
import sqlite3
import time
import warnings
from pathlib import Path

from agent_cli.code_index import build


def test_probe(tmp_path: Path, monkeypatch):
    calls = {"replace": 0, "denied": 0, "replace_s": 0.0, "connect": 0, "connect_s": 0.0}
    real_replace = os.replace

    def counting_replace(src, dst):
        calls["replace"] += 1
        t = time.perf_counter()
        try:
            return real_replace(src, dst)
        except PermissionError:
            calls["denied"] += 1
            raise
        finally:
            calls["replace_s"] += time.perf_counter() - t

    monkeypatch.setattr(os, "replace", counting_replace)
    real_connect = sqlite3.connect

    def timed_connect(*a, **k):
        calls["connect"] += 1
        t = time.perf_counter()
        try:
            return real_connect(*a, **k)
        finally:
            calls["connect_s"] += time.perf_counter() - t

    monkeypatch.setattr(sqlite3, "connect", timed_connect)

    n = 20
    t0 = time.perf_counter()
    for i in range(n):
        (tmp_path / "sample.py").write_text(f"def f{i}():\n    return {i}\n")
    write_s = time.perf_counter() - t0

    builds = []
    for i in range(n):
        (tmp_path / "sample.py").write_text(f"def f{i}():\n    return {i}\n")
        t = time.perf_counter()
        build(tmp_path, tmp_path / ".db", defs_path=None, verbose=False, force_full=True)
        builds.append(time.perf_counter() - t)

    t0 = time.perf_counter()
    for i in range(n):
        p = tmp_path / f"x{i}.db"
        c = real_connect(p)
        c.execute("create table t(a)")
        c.commit()
        c.close()
    raw_sqlite_s = time.perf_counter() - t0

    t0 = time.perf_counter()
    for i in range(n):
        d = tmp_path / f"d{i}"
        d.mkdir()
        (d / "a").write_bytes(b"x")
        real_replace(d / "a", d / "b")
    fs_s = time.perf_counter() - t0

    warnings.warn(
        "PROBE n=%d write=%.3fs build_total=%.3fs build_min=%.3f build_max=%.3f replace=%d denied=%d "
        "replace_s=%.3f connect=%d connect_s=%.3f raw_sqlite=%.3fs fs=%.3fs tmp=%s"
        % (
            n, write_s, sum(builds), min(builds), max(builds), calls["replace"], calls["denied"],
            calls["replace_s"], calls["connect"], calls["connect_s"], raw_sqlite_s, fs_s, tmp_path,
        ),
        stacklevel=1,
    )
