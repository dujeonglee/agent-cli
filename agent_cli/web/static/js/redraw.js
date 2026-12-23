// redraw.js — 화면을 새로 그리기(v10.191.0): 언제 새로 그리나, 그때 사람이 쓰던 글을 어떻게 지키나.
//
// 스트림이 다시 열리면 화면을 새로 그린다. 서버는 새 연결마다 기록 전체를 다시 보내므로, 그대로 받으면 지금 화면 뒤에
// 한 벌이 더 그려진다. 네트워크가 끊겼다 붙을 때(EventSource 가 스스로 다시 붙는다)와 다른 탭이 열려 스트림을 놓았던
// 탭이 다시 보일 때(presence.js) 모두 redraw 하나로 간다.
//
// 쓰던 글은 자리와 함께 지킨다 — 입력창의 글은 쓰던 채널과, ❓ 트레이 답칸의 글은 항목 번호(q-N·c-N)와. 포커스·커서·
// 첨부(📎)는 지키지 않는다. 넣는 곳은 redraw, 꺼내는 곳은 `snapshot_end` 하나다: 명단과 열린 질문·확인이 그 앞에 다 와서
// 자리가 아직 있는지 그때 안다. 저장소가 막힌 브라우저에서는 읽기만 해도 예외가 난다 — 글만 못 지키고 나머지는 그대로다.

import { $input } from "./dom.js";
import { es } from "./sse.js";
import { ovActiveChannel, ovRoster, ovSetChannel } from "./channels.js";

const DRAFTS_KEY = "agentcli_drafts";
let drawn = false; // 스냅샷을 다 그리고 지킨 글도 제자리에 넣었다

function trayAnswers() {
  return Array.from(document.querySelectorAll("#ask-tray .ask-item")).map(function (item) {
    return {
      id: item.getAttribute("data-qid") || item.getAttribute("data-cid"),
      input: item.querySelector(".ask-answer"),
    };
  });
}

/** 화면을 새로 그린다 — 쓰던 글을 넣어 두고 페이지를 다시 띄운다. */
export function redraw() {
  // 다 그리기 전에 또 끊겼으면 앞서 넣어 둔 글이 아직 저장소에 있다 — 빈 화면으로 덮지 않는다
  if (drawn) {
    const answers = {};
    trayAnswers().forEach(function (a) {
      if (a.input.value) answers[a.id] = a.input.value;
    });
    const drafts = { channel: ovActiveChannel, text: $input.value, answers: answers };
    try {
      sessionStorage.setItem(DRAFTS_KEY, JSON.stringify(drafts));
    } catch (e) {
      /* 저장소가 막혔거나 찼다 — 글은 못 지킨다 */
    }
  }
  location.reload();
}

function restoreDrafts() {
  let kept = null;
  try {
    kept = sessionStorage.getItem(DRAFTS_KEY);
    sessionStorage.removeItem(DRAFTS_KEY);
  } catch (e) {
    /* 저장소가 막혔다 — 꺼낼 글이 없다 */
  }
  if (!kept) return;
  const drafts = JSON.parse(kept);
  if (drafts.text) {
    // 쓰던 채널이 사라졌으면(에이전트가 명단에 없다) 글은 버리지 않고 main 에서 보인다
    const alive = ovRoster.some(function (t) { return t.key === drafts.channel; });
    ovSetChannel(alive ? drafts.channel : "main");
    $input.value = drafts.text;
  }
  // 다시 오지 않은 항목의 글은 버린다 — 그 물음은 닫혔다
  trayAnswers().forEach(function (a) {
    if (drafts.answers[a.id]) a.input.value = drafts.answers[a.id];
  });
}

es.addEventListener("snapshot_end", function () {
  if (drawn) return; // 다시 붙은 스트림의 것 — 이미 새로 그리는 중이다
  restoreDrafts();
  drawn = true;
});

let opened = false;
es.addEventListener("open", function () {
  if (opened) redraw();
  opened = true;
});
