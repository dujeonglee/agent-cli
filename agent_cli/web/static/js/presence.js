// ── 탭과 스트림 (v10.191.0) ─────────────────────
// 탭마다 스트림(SSE) 하나가 브라우저의 "한 주소에 6개" 연결(HTTP/1.1) 가운데 하나를 잡는다. 같은 주소의 탭이
// 6개가 되면 그 주소로 가는 요청이 모두 멈춘다 — 같은 방을 여러 탭으로 열 때, agent-board 의 board-proxy 에서는 모든
// 방과 보드가 한 주소라 탭의 합으로.
//
// 규칙 하나: 탭이 열리면 같은 주소의 다른 탭에 알린다({type: "open"}). 그때 숨어 있던 탭은 스트림을 닫고, 다시
// 보일 때 새로 그린다(redraw.js — 다시 붙는 길). 세지 않는다. 탭 하나만 쓰면 아무것도 달라지지 않는다.
//
// ping → pong(path): agent-board 의 보드가 "이 글의 탭이 이미 있나" 를 묻는다(있으면 그 탭을 다시 쓴다).
// BroadcastChannel 이 없는 브라우저에서는 아무것도 하지 않는다.
import { es } from "./sse.js";
import { redraw } from "./redraw.js";

if (typeof BroadcastChannel !== "undefined") {
  const ch = new BroadcastChannel("agentcli_tab_presence");
  let released = false;
  ch.addEventListener("message", function (e) {
    const d = e.data || {};
    if (d.type === "ping") {
      ch.postMessage({
        type: "pong",
        nonce: d.nonce,
        path: location.pathname,
      });
    } else if (d.type === "open" && document.visibilityState === "hidden" && !released) {
      es.close();
      released = true;
    }
  });
  document.addEventListener("visibilitychange", function () {
    if (released && document.visibilityState === "visible") redraw();
  });
  ch.postMessage({ type: "open" });
}
