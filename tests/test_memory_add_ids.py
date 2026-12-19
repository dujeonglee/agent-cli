"""`memory.add` 가 매기는 id 와 파일에 남는 것 — 저장 방식과 무관한 계약.

`add` 는 새 항목에 "지금 저장소의 가장 큰 id + 1" 을 매기고, 그 항목은 다음 `load` 에 보인다. 파일이 어떤 모양으로
끝나든(긴 줄, 개행 없는 끝, 찢긴 줄, 깨진 줄) 같다. 이 파일은 그 계약을 저장 방식을 모르는 눈으로 본다 —
기대값은 `load` 로 읽은 전체에서 센 값이다.
"""

import random

import pytest

from agent_cli import memory


def ids(session_dir) -> list:
    return [e.get("id") for e in memory.load(session_dir)]


def note(session_dir, summary: str = "s", detail: str = "") -> int:
    return memory.add(session_dir, type="note", summary=summary, detail=detail)["id"]


# 읽는 조각(8 KiB)보다 짧은 줄, 조각 하나에 걸치는 줄, 조각 여럿을 덮는 줄
@pytest.mark.parametrize("size", [0, 8000, 8192, 9000, 16300, 16384, 40000, 70000])
def test_the_id_after_a_long_last_line_is_the_next_one(tmp_path, size):
    assert note(tmp_path, "a") == 1
    assert note(tmp_path, "b", "x" * size) == 2
    assert note(tmp_path, "c") == 3
    assert ids(tmp_path) == [1, 2, 3]


def test_a_long_line_of_multibyte_text_does_not_break_the_next_add(tmp_path):
    assert note(tmp_path, "가", "한글" * 3000) == 1  # 한 줄 18 KB, 글자마다 3바이트
    assert note(tmp_path, "c") == 2
    assert ids(tmp_path) == [1, 2]


def test_a_file_without_a_final_newline_keeps_both_entries(tmp_path):
    (tmp_path / "memory.jsonl").write_text(
        '{"id": 1, "type": "note", "summary": "a", "detail": "", "tags": [], "ts": "t"}'
    )
    assert note(tmp_path, "b") == 2
    assert ids(tmp_path) == [1, 2]


def test_a_torn_last_line_does_not_swallow_the_new_entry(tmp_path):
    note(tmp_path, "a")
    with open(tmp_path / "memory.jsonl", "a") as f:
        f.write('{"id": 2, "type": "no')  # 쓰다 끊긴 줄 — 개행 없음
    assert note(tmp_path, "b") == 2
    assert ids(tmp_path) == [1, 2]


def test_a_file_holding_only_a_torn_line_keeps_the_new_entry(tmp_path):
    (tmp_path / "memory.jsonl").write_text('{"id": 1, "type": "no')
    assert note(tmp_path, "a") == 1
    assert ids(tmp_path) == [1]


def test_a_long_corrupt_line_at_the_end_is_skipped(tmp_path):
    note(tmp_path, "a")
    note(tmp_path, "b")
    with open(tmp_path / "memory.jsonl", "a") as f:
        f.write("garbage" * 3000 + "\n")  # 21 KB
    assert note(tmp_path, "c") == 3
    assert ids(tmp_path) == [1, 2, 3]


@pytest.mark.parametrize("content", ["", "\n\n", "   \n"])
def test_a_file_with_no_entry_starts_at_one(tmp_path, content):
    (tmp_path / "memory.jsonl").write_text(content)
    assert note(tmp_path) == 1
    assert ids(tmp_path) == [1]


def test_the_id_follows_what_is_left_after_delete_and_update(tmp_path):
    for _ in range(3):
        note(tmp_path)
    memory.delete(tmp_path, 1)
    memory.update(tmp_path, 2, detail="y" * 9000)
    assert note(tmp_path) == 4
    assert ids(tmp_path) == [2, 3, 4]


def test_add_appends_to_the_file_and_does_not_replace_it(tmp_path):
    """`add` 는 끝에 한 줄을 붙인다 — 파일을 통째로 다시 쓰지 않는다(다시 쓰면 원자 교체라 파일이 새것으로 바뀐다)."""
    path = tmp_path / "memory.jsonl"
    note(tmp_path, "a")
    before, same_file = path.read_bytes(), path.stat().st_ino
    note(tmp_path, "b")
    assert path.stat().st_ino == same_file
    assert path.read_bytes().startswith(before)
    assert path.read_bytes().count(b"\n") == 2


SIZES = [0, 1, 10, 4000, 8180, 8191, 8192, 8193, 16300, 16384, 24576, 33000, 70000]
TEXT = ["x", "한", "🙂", "\\", '"']
JUNK = [
    b"garbage\n",
    b"garbage" * 3000 + b"\n",
    b"garbage" * 9000 + b"\n",
    b'{"id": 99',
    b"\n\n",
    b"[1, 2]\n",
    '{"id": 3, "summary": "한'.encode(),
    b"\r\n",
]


@pytest.mark.parametrize("seed", range(12))
def test_random_edits_give_the_same_ids_as_counting_the_whole_store(tmp_path, seed):
    """add·delete·update 와 깨진 줄·끝 개행 떼기를 섞어도, 새 id 는 언제나 `load` 로 읽은 전체의 가장 큰 id + 1 이고
    더한 항목은 바로 보인다."""
    rnd = random.Random(seed)
    path = tmp_path / "memory.jsonl"
    for _ in range(80):
        before = ids(tmp_path)
        roll = rnd.random()
        if roll < 0.6 or not before:
            ch = rnd.choice(TEXT)
            got = note(tmp_path, "s" + ch, ch * rnd.choice(SIZES))
            assert got == max(before, default=0) + 1
            assert ids(tmp_path) == [*before, got]
        elif roll < 0.72:
            memory.delete(tmp_path, rnd.choice(before))
        elif roll < 0.84:
            memory.update(tmp_path, rnd.choice(before), detail="한" * rnd.choice(SIZES))
        elif roll < 0.92:
            closed = path.read_bytes().endswith(b"\n")
            with open(path, "ab") as f:
                f.write(rnd.choice(JUNK))
            if closed:  # 끝 개행이 없던 파일에 붙이면 마지막 항목의 줄이 깨진다 — 그 뒤의 id 만 본다
                assert ids(tmp_path) == before
        else:
            raw = path.read_bytes()
            if raw.endswith(b"\n"):
                path.write_bytes(raw[:-1])
