// attach.js — 매체 첨부: 📎 버튼·붙여넣기·끌어놓기, 업로드 칩, 방의 모델이 종류마다 보는가.
// (v10.117.0, docs/web-modules/DESIGN.md §8 — 옛 main.js 의 절 [23]; 영상은 5단계)

import { $input, $inputArea, el } from "./dom.js";
import { humanSize } from "./markdown.js";

// ── 매체 첨부 (v10.60.0, docs/vision/DESIGN.md §5·§19) ───────────────
// 세 입구(📎 · 붙여넣기 · 끌어놓기)가 한 함수(`attachFiles`)로 모인다. 파일은
// 고르는 즉시 `api/media/upload` 로 올라가 `.agent-cli/tmp/uploads/` 에
// 들어가고, 칩은 서버가 돌려준 참조(`path`·크기)를 든다. 보내기는 그 경로만
// `api/input` 의 `media` 에 싣는다 — 서버가 다시 검증해 참조를 만든다.
// 종류마다 방의 모델이 보는가는 `api/media/support` (`mediaSupport` — 그림은
// true/false/null(미확인), 영상은 true/false). 못 보는 종류는 칩을 만들지 않고 한 줄로
// 알린다; 둘 다 못 보면 📎 를 숨긴다. 그림 null 은 보통처럼 받는다 — 첫 그림 런이 값을
// 정하고, 런이 끝날 때마다 다시 묻는다. 값이 오면 문서에 `media-support` 를 쏜다 —
// 카드의 "못 봄" 표시(thumbs.js)가 그것을 듣는다(이 모듈은 순환 밖이라 부르지 않는다).
const $attach = document.getElementById("attach");
const $attachInput = document.getElementById("attach-input");
const $attachStrip = document.getElementById("attach-strip");
const attachChips = []; // {chip, path, uploading}
export const mediaSupport = { image: null, video: false };
let attachMsgTimer = null;

const IMAGE_TYPES = ["image/png", "image/jpeg", "image/gif", "image/webp"];
const VIDEO_TYPES = ["video/mp4", "video/quicktime", "video/webm", "video/x-matroska"];
// 브라우저가 형식을 비워 보내는 파일(MKV 등)은 확장자로 — 서버가 파일 머리로 다시 판정한다.
const VIDEO_EXT_RE = /\.(mp4|mov|webm|mkv)$/i;
const CLIP_TITLE_IMAGES = "Attach an image (PNG/JPEG/GIF/WebP) — or paste / drop one here";
const CLIP_TITLE_MEDIA =
  "Attach images or video (PNG/JPEG/GIF/WebP, MP4/MOV/WebM/MKV) — or paste / drop one here";

export function attachRefreshSupport() {
  fetch("api/media/support")
    .then(function (r) { return r.ok ? r.json() : null; })
    .then(function (d) {
      if (!d) return;
      mediaSupport.image = d.image;
      mediaSupport.video = d.video === true;
      $attach.hidden = mediaSupport.image === false && !mediaSupport.video;
      $attach.title = mediaSupport.video ? CLIP_TITLE_MEDIA : CLIP_TITLE_IMAGES;
      $attachInput.accept = IMAGE_TYPES.concat(
        mediaSupport.video ? VIDEO_TYPES.concat([".mp4", ".mov", ".webm", ".mkv"]) : []
      ).join(",");
      document.dispatchEvent(new CustomEvent("media-support"));
    })
    .catch(function () {});
}

export function attachMessage(text) {
  let m = $attachStrip.querySelector(".attach-msg");
  if (!m) {
    m = el("span", ["attach-msg"]);
    $attachStrip.appendChild(m);
  }
  m.textContent = text;
  $attachStrip.hidden = false;
  clearTimeout(attachMsgTimer);
  attachMsgTimer = setTimeout(function () {
    m.remove();
    attachSyncStrip();
  }, 4000);
}

function attachSyncStrip() {
  $attachStrip.hidden = !attachChips.length && !$attachStrip.querySelector(".attach-msg");
}

export function attachReadyPaths() {
  return attachChips.filter(function (c) { return !c.uploading && c.path; })
    .map(function (c) { return c.path; });
}
export function attachBusy() {
  return attachChips.some(function (c) { return c.uploading; });
}
// 보낸 칩만 뗀다(``paths`` — 보낼 때의 `attachReadyPaths`) — 보내는 사이 새로 붙인 칩은 남는다.
export function attachRemove(paths) {
  for (let i = attachChips.length - 1; i >= 0; i--) {
    if (paths.indexOf(attachChips[i].path) >= 0) attachChips.splice(i, 1)[0].chip.remove();
  }
  attachSyncStrip();
}

function fileKind(f) {
  if (!f) return "";
  if (IMAGE_TYPES.indexOf(f.type) >= 0) return "image";
  if (VIDEO_TYPES.indexOf(f.type) >= 0) return "video";
  if ((!f.type || f.type.indexOf("video/") === 0) && VIDEO_EXT_RE.test(f.name || "")) return "video";
  return "";
}

// 받는 형식이 하나라도 있으면 참(붙여넣기의 글 붙여넣기를 막는다). 못 보는 종류는 칩 없이 한 줄.
function attachFiles(files) {
  const list = Array.prototype.filter.call(files || [], function (f) { return fileKind(f); });
  if (!list.length) return false;
  list.forEach(function (f) {
    const kind = fileKind(f);
    if (kind === "image" && mediaSupport.image === false) {
      attachMessage("This model cannot view images — describe it in words");
    } else if (kind === "video" && !mediaSupport.video) {
      attachMessage("This model takes no video input — describe it in words");
    } else {
      attachOne(f, kind);
    }
  });
  return true;
}

// 영상 길이 ``0:31`` · ``1:02:05``.
function clipLength(seconds) {
  const s = Math.round(seconds);
  const h = Math.floor(s / 3600);
  const m = Math.floor((s % 3600) / 60);
  const ss = String(s % 60).padStart(2, "0");
  return h ? h + ":" + String(m).padStart(2, "0") + ":" + ss : m + ":" + ss;
}

// 칩의 미리보기 — 그림은 <img>, 영상은 브라우저가 첫 장면을 그리는 <video>(서버 디코딩 없음).
// 브라우저가 못 푸는 영상(예: 어떤 브라우저의 MKV)은 🎞 상자로. ``meta.seconds`` 는 길이를 안 뒤에 찬다.
function chipPreview(file, kind, meta) {
  const url = URL.createObjectURL(file);
  if (kind === "image") {
    const img = el("img");
    img.src = url;
    img.alt = file.name;
    return img;
  }
  const v = el("video");
  v.muted = true;
  v.playsInline = true;
  v.preload = "metadata";
  v.src = url + "#t=0.1";
  v.addEventListener("loadedmetadata", function () {
    if (isFinite(v.duration)) meta.seconds = v.duration;
    if (meta.onChange) meta.onChange();
  });
  v.addEventListener("error", function () {
    v.replaceWith(el("span", ["film"], "🎞"));
  });
  return v;
}

function attachOne(file, kind) {
  const chip = el("span", ["attach-chip", "uploading"]);
  const meta = { seconds: null, onChange: null };
  chip.appendChild(chipPreview(file, kind, meta));
  const label = el("span", [], file.name || kind);
  chip.appendChild(label);
  const rm = el("span", ["rm"], "✕");
  rm.title = "Remove";
  chip.appendChild(rm);
  $attachStrip.appendChild(chip);
  const entry = { chip: chip, path: "", uploading: true };
  attachChips.push(entry);
  attachSyncStrip();
  rm.addEventListener("click", function () {
    const i = attachChips.indexOf(entry);
    if (i >= 0) attachChips.splice(i, 1);
    chip.remove();
    attachSyncStrip();
  });
  const name = (file.name || kind).replace(/[\\/]/g, "_") || kind;
  fetch("api/media/upload?name=" + encodeURIComponent(name), {
    method: "POST",
    body: file,
  })
    .then(function (r) {
      return r.json().then(function (d) { return { ok: r.ok, d: d }; });
    })
    .then(function (res) {
      if (!res.ok) throw new Error((res.d && res.d.detail) || "upload failed");
      entry.path = res.d.path;
      entry.uploading = false;
      chip.classList.remove("uploading");
      // 그림은 ``경로 (W×H)``, 영상은 ``경로 · 0:31 · 4.1 MB`` (길이를 모르면 뺀다 — 알게 되면 다시 쓴다).
      meta.onChange = function () {
        if (kind === "image") {
          label.textContent = res.d.path + " (" + res.d.width + "×" + res.d.height + ")";
          return;
        }
        const parts = [res.d.path];
        if (meta.seconds != null) parts.push(clipLength(meta.seconds));
        parts.push(humanSize(res.d.bytes));
        label.textContent = parts.join(" · ");
      };
      meta.onChange();
    })
    .catch(function (err) {
      const i = attachChips.indexOf(entry);
      if (i >= 0) attachChips.splice(i, 1);
      chip.remove();
      attachMessage(String(err.message || err));
    });
}

$attach.addEventListener("click", function () { $attachInput.click(); });
$attachInput.addEventListener("change", function () {
  attachFiles($attachInput.files);
  $attachInput.value = "";
});
// 붙여넣기: 클립보드에 매체 파일이 있으면 그것만 받고 글 붙여넣기는 막는다
// (스크린샷 붙여넣기는 글이 비어 있다). 글만 있으면 기본 동작 그대로.
$input.addEventListener("paste", function (e) {
  const files = e.clipboardData && e.clipboardData.files;
  if (files && files.length && attachFiles(files)) e.preventDefault();
});
["dragenter", "dragover"].forEach(function (ev) {
  $inputArea.addEventListener(ev, function (e) {
    if (!e.dataTransfer || !Array.prototype.some.call(e.dataTransfer.types || [], function (t) { return t === "Files"; })) return;
    e.preventDefault();
    $inputArea.classList.add("drop-over");
  });
});
$inputArea.addEventListener("dragleave", function () {
  $inputArea.classList.remove("drop-over");
});
$inputArea.addEventListener("drop", function (e) {
  $inputArea.classList.remove("drop-over");
  if (!e.dataTransfer || !e.dataTransfer.files || !e.dataTransfer.files.length) return;
  e.preventDefault();
  if (attachFiles(e.dataTransfer.files)) return;
  attachMessage(
    mediaSupport.video
      ? "Only PNG, JPEG, GIF, WebP, MP4, MOV, WebM or MKV can be attached"
      : "Only PNG, JPEG, GIF or WebP can be attached"
  );
});
attachRefreshSupport();
