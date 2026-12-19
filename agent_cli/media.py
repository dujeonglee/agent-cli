"""매체 입력 — 종류 표 하나와 그것을 도는 공용 코드 (docs/vision/DESIGN.md §14).

레코드·``messages`` 의 ``content`` 는 끝까지 문자열이다. 매체(그림, 다음 단계의 영상)는
레코드의 별도 필드에 **참조** (:class:`MediaRef` — 경로·mime·바이트·해시, base64 없음) 로
실리고, **공급자 경계** (:func:`expand`) 에서만 조각(parts)으로 펼쳐진다.

종류마다 다른 것은 표 :data:`KINDS` 의 한 줄(:class:`MediaKind`)에 모은다 — 알아보는
형식(매직 바이트), 자리표시 줄, 추정 토큰, 못 보는 모델에 남기는 줄, 보내기 전 바이트.
참조 만들기·보관·올리기·펼치기는 이 표를 도는 공용 코드다. 종류는 참조의 mime 앞부분
(``image/png`` → ``image``)이다.

종류를 보는가(능력 판정)는 공급자 층의 일이라 여기 없다 —
``providers.capabilities.kind_seen`` 을 공급자가 :func:`expand` 에 ``seen`` 으로 넘긴다.

기록은 참조, 내용은 보관본(v10.101.0): 참조를 만들 때 내용을 해시 이름으로 보관소에
복사해 두고, 보낼 때·화면에 그릴 때 그것부터 읽는다 — 같은 경로에 덮어써도 기록된
내용이 남는다. 보관본이 없으면 원본을 해시로 확인해 읽고, 없거나 바뀌었으면 사유 줄로 대신한다.
"""

from __future__ import annotations

import base64
import hashlib
import os
import shutil
import tempfile
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from agent_cli import images, osdep, paths, video
from agent_cli.paths import display_path

#: 사용자가 건넨 파일(CLI ``--image`` 의 워크스페이스 밖 파일, 웹 업로드)을 들여오는
#: 자리 — 종류와 무관하게 하나 (세션 재개 때도 남아야 하므로 세션 디렉토리가 아니라 tmp).
UPLOAD_DIR = ".agent-cli/tmp/uploads"
#: 형식 판정에 읽는 파일 머리 — 그림은 앞 16 바이트, 영상(EBML DocType)은 앞쪽 수십 바이트를 본다.
SNIFF_HEAD = 64
#: 참조를 만들 때 내용을 ``<sha256>.<ext>`` 로 복사해 두는 보관소 (v10.101.0,
#: ``paths.media_dir``). 공급자 경계(:func:`encode`)와 웹 썸네일(``/api/workspace/file?v=``)이
#: 이것부터 읽는다. 워크스페이스 밖에서 본 매체도 사본은 여기(안)로 들어온다. 테스트 seam
#: (conftest 가 테스트마다 tmp 로 돌린다).
_STORE_DIR = paths.media_dir()


@dataclass(frozen=True)
class MediaRef:
    """레코드의 매체 참조 — history.jsonl 에 그대로 적힌다 (base64 없음)."""

    path: str  # 모델이 보는 경로 (``display_path`` 규칙: 워크스페이스 안이면 상대)
    mime: str
    bytes: int
    sha256: str
    width: int = 0
    height: int = 0
    #: 서버가 거절해 막은 매체의 사유 — 모델에게 가는 문장. 비면 막히지 않았다. 재시도가
    #: 성공한 뒤에만 기록에 적힌다(:func:`mark_refs`, ``ContextManager.record_on_media``).
    blocked: str = ""
    #: 매체가 한 줄로 바뀔 때 줄에 싣는 설명 — 따로 호출(그 매체 하나와 지침)이 쓴 글, 줄바꿈은 공백으로 접혔다.
    #: 비면 아직 없다. 한 번 적히면 다시 만들지 않는다(:func:`mark_refs`, docs/vision/DESIGN.md §18).
    description: str = ""

    @property
    def kind(self) -> str:
        """종류 이름 — mime 앞부분 (:data:`KINDS` 의 키)."""
        return self.mime.split("/", 1)[0]

    def to_dict(self) -> dict:
        d: dict = {"path": self.path, "mime": self.mime}
        if self.width or self.height:  # 재는 종류(그림)만 — 영상은 재지 않는다
            d["width"], d["height"] = self.width, self.height
        d["bytes"], d["sha256"] = self.bytes, self.sha256
        if self.blocked:
            d["blocked"] = self.blocked
        if self.description:
            d["description"] = self.description
        return d

    @classmethod
    def from_dict(cls, d: dict) -> MediaRef:
        return cls(
            path=str(d.get("path") or ""),
            mime=str(d.get("mime") or ""),
            bytes=int(d.get("bytes") or 0),
            sha256=str(d.get("sha256") or ""),
            width=int(d.get("width") or 0),
            height=int(d.get("height") or 0),
            blocked=str(d.get("blocked") or ""),
            description=str(d.get("description") or ""),
        )

    @property
    def tokens(self) -> int:
        return KINDS[self.kind].tokens(self)

    @property
    def placeholder(self) -> str:
        """``content`` 에 남는 자리표시 한 줄."""
        return KINDS[self.kind].placeholder(self)


@dataclass(frozen=True)
class MediaKind:
    """매체 종류 하나 — 공용 코드가 종류마다 다르게 하는 것 전부."""

    #: 알아보는 mime → 확장자 (보관본·저장 이름).
    formats: dict[str, str]
    #: 알아보는 형식의 이름 — 사유 문장 ``not a …`` 의 뒤.
    noun: str
    #: 파일 머리(:data:`SNIFF_HEAD` 바이트) → mime, 이 종류가 아니면 None.
    sniff: Callable[[bytes], str | None]
    #: 파일 내용 → 참조에 적을 ``(가로, 세로)``. 못 구하면 사유를 담은 ``ValueError``. 재지 않는 종류는 None.
    measure: Callable[[bytes], tuple[int, int]] | None
    #: ``content`` 의 자리표시 줄.
    placeholder: Callable[[MediaRef], str]
    #: 압축 목록 한 줄의 앞 — ``경로 (크기)`` (그림은 가로×세로, 영상은 바이트).
    label: Callable[[MediaRef], str]
    #: 추정 토큰 (압축 시점 계산).
    tokens: Callable[[MediaRef], int]
    #: 이 종류를 못 보는 모델에 남기는 줄 — 한 메시지에서 같은 줄은 한 번. 설명이 있는 참조는 대신
    #: ``({kind} {path} not shown: {unseen_reason} — description: …)`` 를 참조마다 남긴다.
    unseen_line: Callable[[MediaRef], str]
    #: 못 보는 모델의 사유 — 설명이 있는 참조의 줄에 든다.
    unseen_reason: str
    #: 설명 지침 — 이 종류 하나만 실은 따로 호출의 끝 메시지(§18).
    describe_instruction: str
    #: 보내기 전 ``(mime, bytes)``. 보낼 수 없으면 사유를 담은 ``ValueError``.
    prepare: Callable[[bytes, str], tuple[str, bytes]]
    #: 도구 결과 하나의 상한(창의 1/10)을 이 종류의 매체가 넘겨 붙이지 않을 때 본문 끝 줄 — ``{n}`` 추정 토큰,
    #: ``{cap}`` 상한 (`loop/tool_bridge.py`). 영상은 길이와 무관하게 같은 추정이라 줄여 보라고 하지 않는다.
    over_cap_line: str
    #: 한 호출에 한 종류만 싣는 모델에서 이 종류가 남을 때 밀린 쪽 줄의 ``{later}`` 자리(:data:`MIXED_REASON`).
    came_later: str
    #: 인코딩한 base64 를 세션 내내 기억하는가(:func:`encode`). 거짓이면 판정(해시·실패 사유)만 기억하고 호출마다
    #: 파일을 읽어 인코딩한다 — 영상 하나가 수백 MB 라 메모리에 남기지 않는다(사용자 결정).
    caches_encoding: bool


KINDS: dict[str, MediaKind] = {
    "image": MediaKind(
        formats=images.IMAGE_EXT,
        noun="PNG/JPEG/GIF/WebP image",
        sniff=images.sniff_image,
        measure=images.measure,
        placeholder=lambda r: images.placeholder_line(r.path, r.width, r.height),
        label=lambda r: f"{r.path} ({r.width}×{r.height})",
        tokens=lambda r: images.pixel_tokens(r.width, r.height),
        unseen_line=lambda r: images.NOT_SHOWN_TEXT_MODEL,
        unseen_reason="this model cannot view images",
        describe_instruction=images.DESCRIBE_INSTRUCTION,
        prepare=images.prepare_for_sending,
        over_cap_line=images.OVER_CAP_LINE,
        came_later="images",
        caches_encoding=True,
    ),
    "video": MediaKind(
        formats=video.VIDEO_EXT,
        noun=video.VIDEO_NOUN,
        sniff=video.sniff_video,
        measure=None,
        placeholder=lambda r: video.placeholder_line(r.path, r.bytes),
        label=lambda r: f"{r.path} ({video.human_size(r.bytes)})",
        tokens=lambda r: video.VIDEO_TOKENS,
        unseen_line=lambda r: video.NOT_SHOWN_NO_VIDEO.format(path=r.path),
        unseen_reason="this model takes no video input",
        describe_instruction=video.DESCRIBE_INSTRUCTION,
        prepare=video.prepare_for_sending,
        over_cap_line=video.OVER_CAP_LINE,
        came_later="video",
        caches_encoding=False,
    ),
}

#: 한 호출에 한 종류만 싣는 모델(models.json ``separate_media``)에서 밀린 종류의 참조가 남기는 줄 (결정 7).
MIXED_REASON = (
    "this model takes video and images in separate requests, and {later} came later"
)

#: 알아보는 형식이 아닐 때의 사유 (CLI 오류·웹 400) — 모든 종류의 이름.
NOT_MEDIA = "not a " + " or ".join(k.noun for k in KINDS.values())

#: 모든 종류의 mime → 확장자.
_EXT: dict[str, str] = {m: e for k in KINDS.values() for m, e in k.formats.items()}


def sniff(head: bytes) -> str | None:
    """파일 머리 → 알아보는 mime (어느 종류든), 아니면 None."""
    for kind in KINDS.values():
        mime = kind.sniff(head)
        if mime:
            return mime
    return None


def sniff_file(path: Path) -> str | None:
    """파일의 매체 형식(어느 종류든) — 못 읽거나 알아보는 형식이 아니면 None."""
    try:
        with open(path, "rb") as f:
            return sniff(f.read(SNIFF_HEAD))
    except OSError:
        return None


def make_ref(path: str | Path) -> MediaRef:
    """파일 → :class:`MediaRef`. 알아보는 형식이 아니면 ``ValueError``.

    ``path`` 는 ``display_path`` 규칙으로 적는다 — 워크스페이스 안이면 상대.
    내용은 보관소에 사본을 남긴다. 파일은 청크로 한 번 읽는다 — 해시와 사본을 같은 바이트로 짓고
    (:func:`_copy_hashing`), 크기를 재는 종류(그림)만 사본의 내용을 다시 읽는다. 수백 MB 영상이
    메모리에 통째로 올라오지 않는다(영상 입력 5단계)."""
    p = Path(path)
    with open(p, "rb") as f:
        head = f.read(SNIFF_HEAD)
    mime = sniff(head)
    if mime is None:
        raise ValueError(f"{path}: {NOT_MEDIA}")
    measure = KINDS[mime.split("/", 1)[0]].measure
    tmp, sha, size = _copy_hashing(p)
    try:
        width, height = (
            measure(Path(tmp or p).read_bytes()) if measure is not None else (0, 0)
        )
    except ValueError as e:
        _discard(tmp)
        raise ValueError(f"{path}: {e}") from None
    _keep(tmp, sha, mime)
    return MediaRef(
        path=display_path(p),
        mime=mime,
        bytes=size,
        sha256=sha,
        width=width,
        height=height,
    )


# ── 보관소 — 기록된 내용의 사본 (v10.101.0) ─────────────────────────

#: 파일을 읽는 청크 — 해시·사본·원본 확인이 메모리에 이만큼만 든다.
_CHUNK = 1 << 20


def stored_path(sha: str, mime: str) -> Path:
    """보관본 자리 — ``_STORE_DIR`` 가 상대면 cwd 기준(참조의 경로와 같은 기준:
    ``display_path`` 도 cwd 상대다; 웹 서버의 workspace 는 cwd)."""
    return _STORE_DIR / f"{sha}.{_EXT.get(mime, 'bin')}"


def _copy_hashing(p: Path) -> tuple[str | None, str, int]:
    """``p`` 를 청크로 읽으며 해시를 세고 보관소의 임시 파일에 복사한다 — ``(임시 파일, sha256, 바이트)``.

    해시와 사본이 같은 바이트다(읽는 사이 파일이 바뀌어도 어긋나지 않는다). 보관소에 쓰지 못하면
    (읽기 전용 작업 폴더 등) 임시 파일 없이 해시만 — 그때는 원본 파일을 해시로 확인해 읽는다
    (:func:`resolve_file`). 임시 파일 권한은 ``mkstemp`` 의 0600 — 읽는 쪽(하니스·웹 서버)은 같은
    사용자이고, 워크스페이스 밖에서 본 매체의 사본도 들어오므로 좁은 편이 맞다."""
    digest = hashlib.sha256()
    size = 0
    tmp: str | None = None
    out = None
    try:
        _STORE_DIR.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix=".incoming-", dir=_STORE_DIR)
        out = os.fdopen(fd, "wb")
    except OSError:
        _discard(tmp)
        tmp = None
    with open(p, "rb") as src:
        while chunk := src.read(_CHUNK):
            digest.update(chunk)
            size += len(chunk)
            if out is not None:
                try:
                    out.write(chunk)
                except OSError:
                    out.close()
                    out = None
                    _discard(tmp)
                    tmp = None
    if out is not None:
        out.close()
    return tmp, digest.hexdigest(), size


def _keep(tmp: str | None, sha: str, mime: str) -> None:
    """임시 사본을 ``<sha256>.<ext>`` 로 — 이미 있으면 버린다(같은 해시 = 같은 내용). ``os.replace`` 라
    읽는 쪽이 반쯤 쓴 파일을 보지 않고, 같은 내용을 두 스레드(서브에이전트)가 동시에 보관해도 서로의
    임시 파일을 자르지 않는다. 옮기지 못하면 조용히 넘어간다."""
    if tmp is None:
        return
    dest = stored_path(sha, mime)
    if dest.is_file():
        _discard(tmp)
        return
    try:
        osdep.replace(tmp, dest)
    except OSError:
        _discard(tmp)


def _discard(tmp: str | None) -> None:
    if tmp:
        try:
            os.unlink(tmp)
        except OSError:
            pass


def resolve_file(ref: MediaRef) -> Path | str:
    """기록된 그 내용을 담은 파일 — 보관본, 없으면 해시가 맞는 원본.

    실패하면 사유 문자열("file missing" · "file changed since it was recorded").
    보관본이 없는 건 보관에 실패했거나 보관소를 지운 경우다. 참조는 모두 :func:`make_ref` 가
    만들어 해시가 늘 있다."""
    # mime 을 모르면(웹 ``?v=`` — 해시만 온다) 모든 형식을 다 본다.
    mimes = (ref.mime,) if ref.mime in _EXT else tuple(_EXT)
    for m in mimes:
        kept = stored_path(ref.sha256, m)
        if kept.is_file():
            return kept
    p = Path(ref.path)
    if not p.is_file():
        return "file missing"
    if _file_sha(p) != ref.sha256:
        return "file changed since it was recorded"
    return p


#: ``(path, size, mtime_ns) → sha256`` — 원본 확인이 매번 파일 전체를 해시하지 않게.
_sha_cache: dict[tuple[str, int, int], str] = {}


def _file_sha(p: Path) -> str | None:
    try:
        st = p.stat()
        key = (str(p), st.st_size, st.st_mtime_ns)
        hit = _sha_cache.get(key)
        if hit is None:
            digest = hashlib.sha256()
            with open(p, "rb") as f:
                while chunk := f.read(_CHUNK):
                    digest.update(chunk)
            hit = digest.hexdigest()
            _sha_cache[key] = hit
        return hit
    except OSError:
        return None


# ── 올리기 ──────────────────────────────────────────────────────────


def stage_upload(src: str | Path, workspace: Path | None = None) -> MediaRef:
    """사용자가 건넨 파일을 레코드가 가리킬 수 있는 자리로 들여온다.

    워크스페이스 안 파일은 그대로 참조한다. 밖의 파일은 ``UPLOAD_DIR`` 로
    복사한다(``<epoch>-<이름>``) — 세션 재개 때도 같은 경로가 살아 있도록.
    """
    src_p = Path(src).expanduser()
    if not src_p.is_file():
        raise ValueError(f"{src}: no such file")
    try:
        with open(src_p, "rb") as f:
            head = f.read(SNIFF_HEAD)
    except OSError:
        head = b""
    if sniff(head) is None:
        raise ValueError(f"{src}: {NOT_MEDIA}")
    root = (workspace or Path.cwd()).resolve()
    try:
        src_p.resolve().relative_to(root)
        return make_ref(src_p)
    except ValueError:
        pass
    dest = fresh_upload_path(root, src_p.name)
    shutil.copyfile(src_p, dest)
    return make_ref(dest)


def fresh_upload_path(workspace: Path, name: str, *, subdir: str = UPLOAD_DIR) -> Path:
    """``<workspace>/<subdir>/<epoch>-<name>`` — 비어 있는 새 자리(디렉토리는
    만든다). CLI ``--image`` 복사와 웹 업로드는 ``UPLOAD_DIR``, browser 스크린샷은
    ``images.SCREENSHOT_DIR``, MCP 그림은 ``images.MCP_IMAGE_DIR`` — 전부 같은 규칙으로
    이름을 짓는다; ``name`` 은 호출자가 한 조각(경로 없음)으로 준다."""
    dest_dir = workspace / subdir
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / f"{int(time.time())}-{name}"
    n = 1
    while dest.exists():
        n += 1
        dest = dest_dir / f"{int(time.time())}-{n}-{name}"
    return dest


# ── 토큰 ──────────────────────────────────────────────────────────


def message_media_tokens(msg: dict) -> int:
    """메시지(레코드·요청 메시지 공통 모양)의 매체 추정 토큰 — 막힌 참조는 보내지 않으므로
    세지 않는다(그 자리는 사유 한 줄)."""
    refs = msg.get("media")
    if not isinstance(refs, list) or not refs:
        return 0
    return sum(
        ref.tokens
        for ref in (MediaRef.from_dict(r) for r in refs if isinstance(r, dict))
        if not ref.blocked
    )


def messages_media_tokens(messages: list[dict]) -> int:
    return sum(message_media_tokens(m) for m in messages)


# ── 공급자 경계 — 파일에서 읽어 조각으로 ─────────────────────────────

#: 세션당 ``(path, size, mtime_ns) → (sha256, mime, b64 | None)`` — 같은 매체가 턴마다 다시 인코딩·축소되지 않게.
#: 실패 사유(손상본·바이트 상한)도 같은 키로 문자열을 담는다 (v10.113.0) — 레코드에 남은 손상본을 턴마다 다시
#: 읽고 풀지 않게. base64 를 기억하지 않는 종류(``caches_encoding`` 거짓 — 영상)는 ``b64`` 가 None 이고 판정만 남는다.
_encode_cache: dict[tuple[str, int, int], tuple[str, str, str | None] | str] = {}


def encode(ref: MediaRef) -> tuple[str, str] | str:
    """참조 → ``(mime, base64)``. 실패하면 그 사유 문자열 (파일 없음·해시 불일치·
    종류의 ``prepare`` 가 거절한 사유).

    읽는 파일은 :func:`resolve_file` 이 고른다 — 보관본이 있으면 원본이 그 뒤에
    바뀌었어도 **기록된 내용**이 간다(v10.101.0). 종류가 base64 를 기억하지 않으면(``caches_encoding``)
    판정이 기억돼 있어도 파일을 다시 읽어 인코딩한다."""
    got = resolve_file(ref)
    if isinstance(got, str):
        return got
    p = got
    try:
        st = p.stat()
    except OSError:
        return "file missing"
    key = (str(p), st.st_size, st.st_mtime_ns)
    kind = KINDS[ref.kind]
    hit = _encode_cache.get(key)
    b64: str | None = None
    if hit is None:
        got_b64 = _read_and_encode(p, kind, ref.mime)
        if isinstance(got_b64, str):
            hit = got_b64
        else:
            sha, mime, b64 = got_b64
            hit = (sha, mime, b64 if kind.caches_encoding else None)
        _encode_cache[key] = hit
    if isinstance(hit, str):  # 캐시된 실패 사유 — 같은 파일이면 같은 사유
        return hit
    sha, mime, cached = hit
    if sha != ref.sha256:
        return "file changed since it was recorded"
    if cached is not None:
        return mime, cached
    if b64 is None:  # 판정만 기억하는 종류 — 이번 호출의 바이트를 다시 읽는다
        again = _read_and_encode(p, kind, ref.mime)
        if isinstance(again, str):
            return again
        _sha, mime, b64 = again
    return mime, b64


def _read_and_encode(p: Path, kind: MediaKind, mime: str) -> tuple[str, str, str] | str:
    """파일 하나를 읽어 ``(sha256, 보낼 mime, base64)`` — 못 읽거나 종류의 ``prepare`` 가 거절하면 사유 문자열."""
    try:
        data = p.read_bytes()
    except OSError:
        return "file missing"
    sha = hashlib.sha256(data).hexdigest()
    mime = kind.sniff(data[:SNIFF_HEAD]) or mime
    try:
        mime, data = kind.prepare(data, mime)
    except ValueError as e:
        return str(e)
    return sha, mime, base64.b64encode(data).decode("ascii")


def expand(
    messages: list[dict],
    *,
    seen: Callable[[str], bool],
    parts: dict[str, Callable[[str, str], dict]],
    one_kind: bool = False,
    viewers: frozenset[str] = frozenset(),
) -> list[dict]:
    """참조를 공급자 조각으로 펼친 요청 메시지 목록.

    참조 키는 **항상** 떼어 낸다 — 서버에 모르는 키를 보내지 않는다. 참조마다:
    ① 그 종류를 못 보거나(``seen``) 공급자에 그 종류의 조각(``parts``)이 없으면 종류의
    ``unseen_line`` (한 메시지에서 같은 줄은 한 번) — 모델이 "봤다" 고 착각하지 않게,
    ② 참조가 막혔으면(``blocked``, 서버가 거절한 매체) 그 사유 줄,
    ③ ``one_kind``(models.json ``separate_media``)이면 이 호출에 남는 종류 — 실릴 참조 가운데 가장 나중의 것의
    종류(:func:`_later_kind`) — 가 아닌 참조는 :data:`MIXED_REASON` 줄, ④ 못 읽으면 사유 줄, ⑤ 아니면 조각.
    참조에 설명이 있으면 줄 끝에 ``— description: …`` 를 싣고(§18), 그 종류를 다시 볼 수 있을 때(밀림 —
    ``viewers`` 는 그 루프에 보는 도구가 있는 종류)는 ``— call `view_<kind>` to see it again`` 을 붙인다.
    조각만 있고 글이 비면 글 조각을 싣지 않는다(설명 요청 — 매체 다음에 지침).
    요청은 메시지(= 기록)만의 함수다 — 판정 단위는 이 호출 하나.
    조각이 있으면 ``content`` 가 ``[{"type":"text",…}, 조각, …]`` 가 되고, 줄은 글 끝에
    붙는다. 레코드는 건드리지 않는다.
    """
    keep = _later_kind(messages, lambda k: k in parts and seen(k)) if one_kind else None
    out: list[dict] = []
    for m in messages:
        refs = m.get("media")
        if not isinstance(refs, list) or not refs:
            if "media" in m:
                m = {k: v for k, v in m.items() if k != "media"}
            out.append(m)
            continue
        m = {k: v for k, v in m.items() if k != "media"}
        text = m.get("content")
        text = text if isinstance(text, str) else ""
        pieces: list[dict] = []
        notes: list[str] = []
        for r in refs:
            if not isinstance(r, dict):
                continue
            ref = MediaRef.from_dict(r)
            part = parts.get(ref.kind)
            if part is None or not seen(ref.kind):
                if ref.description:
                    notes.append(_line(ref, KINDS[ref.kind].unseen_reason))
                    continue
                line = KINDS[ref.kind].unseen_line(ref)
                if line not in notes:
                    notes.append(line)
                continue
            if ref.blocked:
                notes.append(_line(ref, ref.blocked))
                continue
            if keep is not None and ref.kind != keep:
                reason = MIXED_REASON.format(later=KINDS[keep].came_later)
                notes.append(_line(ref, reason, again=ref.kind in viewers))
                continue
            got = encode(ref)
            if isinstance(got, str):
                notes.append(_line(ref, got))
                continue
            pieces.append(part(*got))
        if notes:
            text = "\n".join([text, *notes]).strip()
        if pieces:
            head = [{"type": "text", "text": text}] if text else []
            m["content"] = [*head, *pieces]
        else:
            m["content"] = text
        out.append(m)
    return out


def _line(ref: MediaRef, reason: str, *, again: bool = False) -> str:
    """싣지 않는 참조의 줄 — ``({kind} {path} not shown: {reason})``, 설명이 있으면 ``— description: …`` 와
    (``again`` — 그 루프에서 다시 볼 수 있을 때) ``— call `view_<kind>` to see it again`` 을 닫는 괄호 앞에."""
    tail = ""
    if ref.description:
        tail = f" — description: {ref.description}"
        if again:
            tail += f" — call `view_{ref.kind}` to see it again"
    return f"({ref.kind} {ref.path} not shown: {reason}{tail})"


def _later_kind(messages: list[dict], can_show: Callable[[str], bool]) -> str | None:
    """실릴 참조(보일 수 있는 종류 — ``can_show`` — 이고 막히지 않음) 가운데 가장 나중의 것의 종류 — 없으면 None."""
    later = None
    for m in messages:
        for r in m.get("media") or []:
            if not isinstance(r, dict):
                continue
            ref = MediaRef.from_dict(r)
            if not ref.blocked and can_show(ref.kind):
                later = ref.kind
    return later


def pushed_out(messages: list[dict], can_show: Callable[[str], bool]) -> list[MediaRef]:
    """한 호출에 한 종류만 싣는 모델에서 이 호출에 밀려 줄이 될 참조 — :func:`expand` 의 ``one_kind`` 와 같은
    판정(:func:`_later_kind`). 보일 수 있는 종류이고 막히지 않았는데 가장 나중 종류가 아닌 것, 같은 sha256 은 한 번.
    설명 호출(§18)이 이 목록을 본다."""
    keep = _later_kind(messages, can_show)
    out: list[MediaRef] = []
    for m in messages:
        for r in m.get("media") or []:
            if not isinstance(r, dict):
                continue
            ref = MediaRef.from_dict(r)
            if (
                not ref.blocked
                and can_show(ref.kind)
                and ref.kind != keep
                and ref.sha256 not in {x.sha256 for x in out}
            ):
                out.append(ref)
    return out


def left_out(messages: list[dict], can_show: Callable[[str], bool]) -> dict[str, str]:
    """:func:`pushed_out` 의 참조마다 나중 종류의 이름(``came_later`` — ``images``·``video``) — sha256 → 이름.
    웹 카드의 "빠짐" 표시가 본다(``render_media_view``)."""
    later = _later_kind(messages, can_show)
    if later is None:
        return {}
    return {r.sha256: KINDS[later].came_later for r in pushed_out(messages, can_show)}


def describe_request(ref: MediaRef) -> list[dict]:
    """설명 요청의 메시지 — 그 매체 하나(글 없이) 다음에 종류의 지침(결정 16 — 대화는 싣지 않는다)."""
    return [
        {"role": "user", "content": "", "media": [ref.to_dict()]},
        {"role": "user", "content": KINDS[ref.kind].describe_instruction},
    ]


# ── 서버가 거절한 매체 막기 (docs/vision/DESIGN.md §15) ──────────────────


def mark_refs(refs: list, field: str, values: dict[str, str]) -> list | None:
    """참조 목록에서 sha256 이 ``values`` 에 있는 참조에 칸 ``field`` 를 얹은 새 목록 — 바뀐 것이 없으면 None.
    이미 그 칸이 있는 참조는 그대로 둔다(처음 값이 남는다 — 막음의 첫 사유, 한 번 만든 설명). 칸은 ``blocked``
    (서버가 거절한 사유, §15)와 ``description``(설명, §18)."""
    out, changed = [], False
    for r in refs:
        if isinstance(r, dict) and not r.get(field) and r.get("sha256") in values:
            r = {**r, field: values[r["sha256"]]}
            changed = True
        out.append(r)
    return out if changed else None


def with_marks(messages: list[dict], field: str, values: dict[str, str]) -> list[dict]:
    """요청 메시지의 **사본** — ``values`` 의 매체에 칸 ``field`` 를 얹은 모양. 재시도가 아직 기록하지 않은
    뺌(``blocked``)을 요청에만 얹을 때 쓴다(기록·캐시는 그대로). ``values`` 가 비면 그대로 돌려준다."""
    if not values:
        return messages
    out = []
    for m in messages:
        refs = m.get("media")
        marked = mark_refs(refs, field, values) if isinstance(refs, list) else None
        out.append({**m, "media": marked} if marked is not None else m)
    return out


def unblocked_media(messages: list[dict]) -> list[MediaRef]:
    """요청에 실린, 막히지 않은 매체 — 같은 내용(sha256)은 한 번, 처음 본 순서."""
    out: list[MediaRef] = []
    for m in messages:
        for r in m.get("media") or []:
            if not isinstance(r, dict):
                continue
            ref = MediaRef.from_dict(r)
            if not ref.blocked and ref.sha256 not in {x.sha256 for x in out}:
                out.append(ref)
    return out


def new_media(messages: list[dict]) -> list[MediaRef]:
    """마지막 ``assistant`` 메시지 뒤에 실린, 막히지 않은 매체 — 마지막으로 성공한 호출 뒤에
    들어온 것. 성공한 호출의 응답이 assistant 레코드로 남으므로 기록만으로 정해진다(새 런·
    resume 에도 같다). 같은 내용(sha256)은 한 번."""
    last = max(
        (i for i, m in enumerate(messages) if m.get("role") == "assistant"),
        default=-1,
    )
    out: list[MediaRef] = []
    for m in messages[last + 1 :]:
        for r in m.get("media") or []:
            if not isinstance(r, dict):
                continue
            ref = MediaRef.from_dict(r)
            if not ref.blocked and ref.sha256 not in {x.sha256 for x in out}:
                out.append(ref)
    return out
