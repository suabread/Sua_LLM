"use strict";

// Pins identify positions in one append-only conversation. The server always
// reads the original text and checks the project, revision and turn count.
const chatContext = (() => {
  const dialog = $("chat-context"), field = $("context-filter"), results = $("context-results");
  const auto = $("context-auto"), opener = $("open-context"), messages = $("messages");
  const pinned = $("context-pinned"), all = $("context-all"), summary = $("context-summary");
  const statuses = {updated:"변경됨", current:"기록", conflict:"확인 필요", withdrawn:"철회됨"};
  let config, transcript, conditions, filter, loading, saving = false;

  function mark(button, index) {
    const fixed = config.pins.includes(index);
    button.title = fixed ? "질문 고정 해제" : "이 대화의 답변에 질문 고정";
    button.setAttribute("aria-label", button.title);
    button.setAttribute("aria-pressed", String(fixed));
    button.dataset.index = index;
  }
  function reset(value) {
    config = value || {automatic:true, pins:[], revision:0};
    const count = config.pins.length, badge = opener.querySelector("span");
    badge.hidden = !count;
    badge.textContent = count;
    opener.title = "이 대화에서 찾기" + (count ? " · 고정 " + count + "개" : "");
    auto.checked = config.automatic;
    pinned.textContent = "고정 " + count;
  }
  function fail(message) {
    if (dialog.open) errorText("context-error", message);
    else toast(message);
  }
  async function save(changes) {
    if (busy() || saving) return;
    const id = state.current;
    if (!id) return;
    if (changes.pins?.length > 3) return fail("최대 3개까지 고정할 수 있어요. 기존 고정을 먼저 풀어 주세요.");
    saving = state.loading = auto.disabled = true;
    resizeInput();
    errorText("context-error");
    try {
      const value = await request("chats/" + id + "/context", "PUT", {
        project_id:state.projectId, count:messages.childElementCount, ...config, ...changes
      });
      if (state.current !== id) return;
      reset(value);
      for (const button of messages.querySelectorAll(".question-pin")) mark(button, Number(button.dataset.index));
      if (dialog.open) render(true);
      else toast("고정 질문 " + config.pins.length + "개 · 이 대화에서만 적용해요.");
    } catch (error) {
      auto.checked = config.automatic;
      fail(error.message);
    } finally {
      saving = state.loading = auto.disabled = false;
      resizeInput();
    }
  }
  function pinButton(index) {
    const button = iconButton("pin", "질문 고정", () => {
      const pins = config.pins.includes(index) ? config.pins.filter(i => i !== index) : [...config.pins, index];
      save({pins});
    });
    button.classList.add("question-pin");
    mark(button, index);
    return button;
  }
  function decorate(pair, answer, tag) {
    if (!answer.trim() || (tag && !tag.startsWith("local:")) || pair.question.startsWith("[작업]") ||
        answer.trimStart().startsWith("[작업 결과]") || /\[(응답 실패\]|응답 중지\]|답변 길이 제한)/.test(answer) ||
        Array.from(pair.question).length > 1000) return;
    const index = pair.index - 1;
    messages.children[index]?.querySelector(".question-actions")?.append(pinButton(index));
  }
  function locate(index, term) {
    if (dialog.open) dialog.close();
    if (drawer()) sidebar(false);
    const turn = messages.children[index];
    if (!turn) return;
    turn.tabIndex = -1;
    turn.focus({preventScroll:true});
    revealTurn(index, term);
    turn.classList.add("context-target");
    setTimeout(() => turn.classList.remove("context-target"), 2000);
  }
  function references(reply, earlier) {
    const group = el("details", "earlier");
    group.append(el("summary", "", "이전 질문 " + earlier.length + "개 참조"));
    for (const item of earlier) {
      const button = el("button", "context-link");
      button.append(el("small", "", (item.pinned ? "고정" : "자동") + " · 원문으로 이동"),
        el("span", "", item.excerpt));
      button.onclick = () => locate(item.index, item.excerpt);
      group.append(button);
    }
    reply.append(group);
  }

  function conditionCard(item) {
    const box = el("section", "condition " + item.status);
    const heading = el("h3");
    heading.append(el("span", "", item.topic + " · " + item.field), el("small", "", statuses[item.status]));
    box.append(heading);
    item.entries.forEach(({index, excerpt}, i) => {
      const link = el("button", "context-link");
      const label = (i ? "이전" : "최근") + " · " + (index + 1) + "번째 메시지";
      link.append(el("small", "", label), el("span", "", excerpt));
      link.onclick = () => locate(index, excerpt);
      box.append(link);
    });
    return box;
  }

  function disputes(reply, conflicts) {
    const group = el("details", "review-notes review-warning");
    group.open = true;
    group.append(el("summary", "", "확인이 필요한 조건 " + conflicts.length + "개"),
      el("p", "", "같은 항목에 서로 다른 기록이 있어요. 원문을 확인하고 사용할 값을 알려 주세요."));
    for (const item of conflicts) group.append(conditionCard(item));
    reply.append(group);
  }

  function render(keepScroll = false) {
    if (!transcript) return;
    const scroll = keepScroll ? results.scrollTop : 0, query = field.value.trim().toLowerCase();
    const visible = keepScroll ? results.querySelectorAll(".context-row").length : 0;
    const focused = keepScroll && results.contains(document.activeElement) ? document.activeElement.dataset.index : null;
    all.setAttribute("aria-pressed", String(filter === all));
    pinned.setAttribute("aria-pressed", String(filter === pinned));
    summary.setAttribute("aria-pressed", String(filter === summary));
    results.replaceChildren();
    if (filter === summary) {
      const items = conditions.filter(item => [item.topic, item.field, statuses[item.status],
        ...item.entries.map(e => e.excerpt)].some(text => text.toLowerCase().includes(query)));
      $("context-count").textContent = items.length + "건";
      results.append(el("p", "recap-intro", "내가 쓴 날짜·장소·수량 등 최근 조건을 최대 12개 모았어요. 항목을 누르면 원문으로 이동합니다."));
      if (!items.length) results.append(el("p", "empty", query ? "일치하는 조건이 없어요." : "아직 정리할 조건이 없어요."));
      for (const item of items) results.append(conditionCard(item));
      results.scrollTop = scroll;
      return;
    }
    const hits = [];
    transcript.forEach((m, index) => {
      if (filter === pinned && !config.pins.includes(index)) return;
      const at = query ? m.content.toLowerCase().indexOf(query) : 0;
      if (at >= 0) hits.push({index, at, ...m});
    });
    $("context-count").textContent = hits.length + "건";
    if (!hits.length) {
      results.append(el("p", "empty", query ? "일치하는 메시지가 없어요." : "고정한 질문이 없어요."));
    }
    // Newest first, rendering a page at a time even for long transcripts.
    function more(limit = 40) {
      const end = Math.max(0, hits.length - limit);
      while (hits.length > end) {
        const {index, at, role, content} = hits.pop();
        const row = el("div", "context-row"), link = el("button", "context-link");
        const start = Math.max(0, at - 35), after = at + query.length;
        const excerpt = el("span", "", (start ? "…" : "") + content.slice(start, at));
        if (query) excerpt.append(el("mark", "", content.slice(at, after)));
        excerpt.append(content.slice(after, after + 115) + (content.length > after + 115 ? "…" : ""));
        link.append(el("small", "", (role === "user" ? "나" : "수아") + " · " + (index + 1) + "번째 메시지"), excerpt);
        link.onclick = () => locate(index, field.value.trim());
        row.append(link);
        if (messages.children[index]?.querySelector(".question-pin")) row.append(pinButton(index));
        results.append(row);
      }
      if (hits.length) {
        const next = el("button", "secondary", "더 보기");
        next.onclick = () => { next.remove(); more(); };
        results.append(next);
      }
    }
    more(Math.max(40, visible));
    results.scrollTop = scroll;
    if (focused != null) {
      const target = results.querySelector(`.question-pin[data-index="${focused}"]`);
      (target || pinned).focus({preventScroll:true});
    }
  }
  async function open() {
    if (busy() || !state.current || dialog.open) return;
    const id = state.current, controller = loading = new AbortController();
    field.value = "";
    filter = all;
    auto.disabled = true;
    transcript = null;
    results.replaceChildren();
    $("context-count").textContent = "불러오는 중…";
    errorText("context-error");
    dialog.showModal();
    field.focus();
    try {
      const chat = await request("chats/" + id + "/recap", "GET", null, controller.signal);
      if (controller !== loading || !dialog.open) return;
      if (state.current !== id || (chat.project_id ?? null) !== state.projectId ||
          messages.childElementCount !== chat.messages.length || (chat.context?.revision || 0) !== config.revision) {
        throw new Error("다른 탭에서 대화가 바뀌었어요. 대화를 다시 열어 주세요.");
      }
      transcript = chat.messages;
      conditions = chat.recap;
      auto.disabled = false;
      render();
    } catch (error) {
      if (!controller.signal.aborted) {
        $("context-count").textContent = "";
        fail(error.message);
      }
    }
  }
  dialog.onclose = () => {
    if (dialog.open) return;
    loading?.abort();
    transcript = conditions = null;
    results.replaceChildren();
    field.value = "";
  };
  dialog.oncancel = event => { if (saving) event.preventDefault(); };
  field.oninput = () => render();
  field.onkeydown = event => {
    if (event.isComposing) return;
    if (event.key === "Enter") results.querySelector(".context-link")?.click();
    if (event.key === "Escape" && field.value) {
      event.preventDefault();
      field.value = "";
      render();
    }
  };
  auto.onchange = () => save({automatic:auto.checked});
  for (const tab of [all, pinned, summary]) {
    tab.onclick = () => { filter = tab; render(); };
  }
  opener.onclick = open;
  reset();
  return {open, reset, decorate, references, disputes, revision:() => config.revision};
})();
