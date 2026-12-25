// ── 탭과 스트림 (v10.192.0) ─────────────────────
// 탭마다 스트림(SSE) 하나가 브라우저의 "한 주소에 6개" 연결(HTTP/1.1) 가운데 하나를 잡는다. 6개가 다 잡히면 그
// 주소로 가는 요청이 모두 멈춘다 — 같은 방을 여러 탭으로 열 때, agent-board 의 board-proxy 에서는 모든 방과 보드가
// 한 주소라 탭의 합으로.
//
// 규칙 하나: 한 주소에서 방 탭이 잡는 스트림은 LIMIT 개까지다. 방 탭은 뜰 때 누가 스트림을 잡고 있나 묻고
// (who → held), 자기까지 넣어 넘으면 넘는 만큼, 숨어 있는 탭 가운데 마지막으로 보인 때가 가장 오래된 것부터 놓으라고
// 한다(release). 놓은 탭은 다시 보일 때 새로 그린다(redraw.js) — 그 탭도 다시 뜨며 같은 물음을 한다. 보이는 탭은
// 놓지 않고, 넘지 않으면 아무도 놓지 않는다.
//
// 얼려지는 탭은 물음에 답하지 못하므로 얼기 전에 스스로 놓는다.
//
// 보드(agent-board)와의 약속 둘: open 은 방 탭이 떴다는 알림이다 — 숨어 있는 보드 탭이 듣고 제 스트림을 놓는다(방 탭은
// 듣지 않는다). ping → pong(path) 은 보드의 "이 글의 탭이 이미 있나" 에 답한다(있으면 그 탭을 다시 쓴다).
// BroadcastChannel 이 없는 브라우저에서는 아무것도 하지 않는다.
import { es } from "./sse.js";
import { redraw } from "./redraw.js";

const LIMIT = 4; // 남는 연결은 보드 탭의 스트림과 요청이 쓴다
const ASK_MS = 150; // 물음의 답을 모으는 시간

if (typeof BroadcastChannel !== "undefined") {
  const ch = new BroadcastChannel("agentcli_tab_presence");
  const me = String(Date.now()) + Math.random();
  let released = false;
  let hidden = document.visibilityState === "hidden";
  let seen = Date.now(); // 숨어 있는 탭이 마지막으로 보인 때

  function release() {
    es.close();
    released = true;
  }
  function redrawIfReleased() {
    if (released && document.visibilityState === "visible") redraw();
  }

  ch.addEventListener("message", function (e) {
    const d = e.data || {};
    if (d.type === "ping") {
      ch.postMessage({ type: "pong", nonce: d.nonce, path: location.pathname });
    } else if (d.type === "who" && !released) {
      ch.postMessage({
        type: "held",
        nonce: d.nonce,
        id: me,
        hidden: hidden,
        seen: hidden ? seen : Date.now(),
      });
    } else if (d.type === "release" && d.id === me && hidden) {
      release();
    }
  });
  document.addEventListener("visibilitychange", function () {
    const now = document.visibilityState === "hidden";
    if (now && !hidden) seen = Date.now();
    hidden = now;
    redrawIfReleased();
  });
  document.addEventListener("freeze", release);
  document.addEventListener("resume", redrawIfReleased);

  // 뜰 때 한 번 묻는다. 같은 때 뜨는 탭도 곧 스트림을 잡으므로, 그 탭의 who 를 들어 함께 센다
  const held = new Map(); // 탭 id → 답
  const starting = new Set(); // 같은 때 뜨는 탭의 id
  function collect(e) {
    const d = e.data || {};
    if (d.type === "held" && d.nonce === me) held.set(d.id, d);
    else if (d.type === "who") starting.add(d.nonce);
  }
  ch.addEventListener("message", collect);
  setTimeout(function () {
    ch.removeEventListener("message", collect);
    const holding = new Set([me, ...held.keys(), ...starting]);
    const over = holding.size - LIMIT;
    if (over <= 0) return;
    Array.from(held.values())
      .filter(function (h) { return h.hidden; })
      .sort(function (a, b) { return a.seen - b.seen; })
      .slice(0, over)
      .forEach(function (h) { ch.postMessage({ type: "release", id: h.id }); });
  }, ASK_MS);
  ch.postMessage({ type: "who", nonce: me });
  ch.postMessage({ type: "open" });
}
