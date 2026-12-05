// thumbs.js — 사용자 말풍선(renderUserMessage) + 매체 썸네일·플레이어 줄.
// (v10.117.0, docs/web-modules/DESIGN.md §8 — 옛 main.js 의 절 [13]·[14])

import { el, elHtml } from "./dom.js";
import { escapeAndFormat, humanSize, mediaUrl } from "./markdown.js";
import { scheduleScroll } from "./scroll.js";
import { mediaSupport } from "./attach.js";
import { finishCard, MAIN } from "./timeline.js";
import { ctxViewKey } from "./frames.js";

// ── Card renderers ─────────────────────────

/** 사용자 말풍선. ``author`` 가 있으면 내용 앞의 `[닉]: ` 접두를 떼어
 * **별도 라벨**로 돌린다 — 단독 세션에선 오른쪽 파란 말풍선이 이미 "나"라
 * 접두가 순수 소음이고, 여러 명일 때만 누가 보냈는지가 정보다.
 *
 * 표시 여부는 CSS(`body.multi-viewer`)가 정한다. 렌더 시점에 뷰어 수로
 * 분기하면 **스냅샷 재생 순서에 종속**된다(`viewers` 가 늦게 오면 이미 그린
 * 카드들이 영영 안 바뀐다). 클래스 토글이면 나중에 온 뷰어 정보가 과거
 * 카드에도 소급된다. */
// ── 매체 썸네일·플레이어 (v10.60.0, 영상은 5단계 — docs/vision/DESIGN.md §7·§19) ─────
// 사용자 말풍선·관찰 본문 아래 같은 줄. 원본은 `api/workspace/file?path=` —
// 워크스페이스 안 매체만 서빙된다(서버가 파일 머리로 거른다). 참조에 해시가 있으면 `&v=` 로
// 그때의 내용(보관본). 그림은 <img>(클릭하면 원본이 새 탭에), 영상은 그 자리에서 재생하는
// <video controls> — 탐색은 서버의 범위 응답(206)으로 일부만 받는다.
const PLACEHOLDER_RE = /^\[(image: .+ \(\d+×\d+\)|video: .+ \(\d+(\.\d)? (B|KB|MB|GB)\))\]$/;
function refVersion(ref) {
  return ref && /^[0-9a-f]{64}$/.test(ref.sha256 || "") ? ref.sha256 : "";
}
function refKind(ref) {
  return String((ref && ref.mime) || "").split("/")[0] === "video" ? "video" : "image";
}
// 캡션·복사의 크기 — 그림 ``W×H``, 영상 ``4.1 MB`` (서버의 자리표시 줄과 같은 글).
function refSize(ref) {
  return refKind(ref) === "video" ? humanSize(ref.bytes || 0) : ref.width + "×" + ref.height;
}
function placeholderOf(ref) {
  return "[" + refKind(ref) + ": " + ref.path + " (" + refSize(ref) + ")]";
}
function videoPlayer(ref, url) {
  const v = el("video");
  v.controls = true;
  v.playsInline = true;
  v.preload = "metadata";
  v.src = url;
  // 브라우저가 못 푸는 형식 — 플레이어 대신 한 줄과 내려받기.
  v.addEventListener("error", function () {
    const line = el("span", ["no-play"], "This browser cannot play this file — ");
    const a = el("a", [], "download it");
    a.href = url;
    a.download = ref.path.split("/").pop();
    line.appendChild(a);
    v.replaceWith(line);
  });
  return v;
}
// ── 표시 줄 (5단계) — 썸네일·플레이어가 모델에게 어떻게 갔는가 ──────────────
// 규칙 하나: 그 내용(sha256)의 기록 칸 + 그 스코프의 마지막 호출 + 방의 능력. 우선순위는
// 막힘 > 못 봄 > 빠짐, 설명은 그 아래 접힌 줄. 막힘·못 봄은 흐리게(다시 실리지 않는다), 빠짐은
// 흐리지 않는다(다음 호출에 돌아올 수 있다).
// - 기록 칸(`blocked`·`description`): 참조에 실려 오고(재생·resume), 라이브는 `media_mark` 이벤트.
//   처음 값이 남는다(기록의 `mark_refs` 와 같다).
// - 마지막 호출(`media_view`, 스코프별): 그 호출에서 다른 종류가 나중이라 빠진 sha256 → 나중 종류.
// - 방의 능력(`mediaSupport`, attach.js): 그 종류가 false 면 못 봄 — 값이 오면 `media-support`.
const mediaMarks = {}; // sha256 → {blocked, description}
const leftOut = {}; // 열쇠(ctxViewKey) → {sha256: "images" | "video"}
function noteMarks(sha, marks) {
  if (!sha) return;
  const m = mediaMarks[sha] || (mediaMarks[sha] = {});
  ["blocked", "description"].forEach(function (f) {
    if (marks[f] && !m[f]) m[f] = marks[f];
  });
}
function stateOf(item) {
  const sha = item.dataset.sha;
  const kind = item.dataset.kind;
  const m = mediaMarks[sha] || {};
  if (m.blocked) return { icon: "⛔", text: "Blocked by the server: " + m.blocked, off: true };
  if (mediaSupport[kind] === false) {
    return {
      icon: "⊘",
      text: kind === "video"
        ? "Not shown to the model — it takes no video input"
        : "Not shown to the model — it cannot view images",
      off: true,
    };
  }
  const later = (leftOut[ctxViewKey(item.dataset.scope)] || {})[sha];
  if (later) return { icon: "↷", text: "Left out of the last request — " + later + " came later", off: false };
  return null;
}
function applyState(item) {
  const box = item.querySelector(".media-state");
  box.textContent = "";
  const st = stateOf(item);
  item.classList.toggle("media-off", !!(st && st.off));
  if (st) {
    const line = el("div", ["media-mark"]);
    line.appendChild(el("span", ["ic"], st.icon));
    line.appendChild(el("span", [], st.text));
    box.appendChild(line);
  }
  const d = (mediaMarks[item.dataset.sha] || {}).description;
  if (d) {
    const det = el("details", ["media-desc"]);
    det.appendChild(el("summary", [], "Description"));
    det.appendChild(el("div", [], d));
    box.appendChild(det);
  }
}
function applyAll() {
  document.querySelectorAll(".thumbs .media-item").forEach(applyState);
}
// 이벤트 `media_mark` {field, values: {sha256: 값}} — 기록에 칸이 적혔다.
export function noteMediaMark(d) {
  const values = (d && d.values) || {};
  Object.keys(values).forEach(function (sha) {
    const marks = {};
    marks[d.field] = values[sha];
    noteMarks(sha, marks);
  });
  applyAll();
}
// 이벤트 `media_view` {left_out: {sha256: 나중 종류}, task_id} — 그 스코프의 마지막 호출.
export function noteMediaView(d) {
  leftOut[ctxViewKey((d && d.task_id) || "")] = (d && d.left_out) || {};
  applyAll();
}
document.addEventListener("media-support", applyAll);

// ``scope`` = 카드가 속한 스코프(이벤트의 task_id·에이전트 채널 key, main 은 "") — "빠짐" 을 그 스코프의
// 마지막 호출로 본다.
export function thumbStrip(media, scope) {
  const strip = el("div", ["thumbs"]);
  media.forEach(function (ref) {
    if (!ref || !ref.path) return;
    const url = mediaUrl(ref.path, refVersion(ref)); // 상대 URL — <base href> 아래로 풀린다
    const kind = refKind(ref);
    const item = el("div", ["media-item", kind]);
    item.dataset.sha = ref.sha256 || "";
    item.dataset.kind = kind;
    item.dataset.scope = scope || "";
    if (kind === "video") {
      item.appendChild(videoPlayer(ref, url));
    } else {
      const a = el("a");
      a.href = url;
      a.target = "_blank";
      a.rel = "noopener";
      const img = el("img");
      img.src = url;
      img.alt = ref.path;
      img.loading = "lazy";
      a.appendChild(img);
      item.appendChild(a);
    }
    item.appendChild(el("span", ["cap"], ref.path + " (" + refSize(ref) + ")"));
    item.appendChild(el("div", ["media-state"]));
    noteMarks(ref.sha256, ref);
    applyState(item);
    strip.appendChild(item);
  });
  return strip;
}
// 작은 썸네일 줄 (v10.61.3): 대기 줄·런 머리처럼 **접힌 채로도** 매체가 있다는
// 사실이 보여야 하는 자리. 28px, 캡션 없음(제목에 경로). 펼치면 `thumbStrip`.
// 영상은 🎞 상자 — 접힌 줄은 "있다" 만 말한다(디코딩은 펼친 카드에서만).
export function miniThumbs(media) {
  const strip = el("span", ["mini-thumbs"]);
  (Array.isArray(media) ? media : []).forEach(function (ref) {
    if (!ref || !ref.path) return;
    const title = ref.path + " (" + refSize(ref) + ")";
    if (refKind(ref) === "video") {
      const film = el("span", ["film"], "🎞");
      film.title = title;
      strip.appendChild(film);
      return;
    }
    const img = el("img");
    img.src = mediaUrl(ref.path, refVersion(ref));
    img.alt = ref.path;
    img.title = title;
    strip.appendChild(img);
  });
  return strip;
}
// 레코드의 자리표시 줄(`[image: path (W×H)]`·`[video: path (4.1 MB)]`)은 썸네일이 대신 말한다 —
// 재생 카드의 본문에서 뗀다(라이브 에코는 애초에 없다).
function stripPlaceholders(text) {
  return text
    .split("\n")
    .filter(function (line) { return !PLACEHOLDER_RE.test(line); })
    .join("\n")
    .replace(/\n+$/, "");
}

export function renderUserMessage(content, ts, author, hidx, media) {
  const card = el("div", ["card", "card-user"]);
  if (hidx != null) card.dataset.hidx = String(hidx);
  let body = content;
  if (author) {
    const tag = "[" + author + "]: ";
    if (body.startsWith(tag)) body = body.slice(tag.length);
  }
  const imgs = Array.isArray(media) ? media : [];
  if (imgs.length) body = stripPlaceholders(body);
  const bubble = elHtml("div", ["bubble"], escapeAndFormat(body));
  if (author) bubble.insertBefore(el("span", ["who"], author), bubble.firstChild);
  if (imgs.length) bubble.appendChild(thumbStrip(imgs));
  card.appendChild(bubble);
  card._md = function () {
    const lines = imgs.map(placeholderOf);
    return "**👤 " + (author || "user") + "**\n\n" + [body].concat(lines).filter(Boolean).join("\n");
  };
  // main 에 두는 것을 **명시**한다 — 에이전트 채널의 사용자 입력은 여기
  // 오지 않는다 — `api/agent/<key>/input` 을 거쳐 `agent_msg` 왕래 줄로 온다.
  finishCard(card, { ts: ts, task_id: MAIN.task_id });
  scheduleScroll();
}
