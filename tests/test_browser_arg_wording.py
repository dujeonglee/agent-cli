"""`browser` 인자 설명 — 모델이 읽는 글이 동작을 말한다 (묶음 G Q3).

"find" 의 `regex` 는 대소문자를 무시하고(`browser.py` `re.IGNORECASE`), "type" 은 칸의 값을 바꿔 채운다(`loc.fill`).
설명 문장은 바이트 그대로 고정한다 — 바꾸려면 이 테스트와 함께."""

from __future__ import annotations

from agent_cli.tools.browser_tool import BrowserTool

PROPS = BrowserTool.parameters["properties"]


def test_text_says_what_type_and_find_do():
    assert PROPS["text"]["description"] == (
        '"type": the text to enter — it replaces what the field holds; '
        '"find": substring to look for (case-insensitive)'
    )


def test_regex_says_what_find_does():
    assert PROPS["regex"]["description"] == (
        '"find": regular expression instead of `text` (case-insensitive)'
    )
