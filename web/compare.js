"use strict";

const comparison = (() => {
  const dialog = $("compare-dialog"), review = $("compare-confirm"), question = $("compare-question");
  const selectors = [$("compare-a"), $("compare-b")];
  const start = $("compare-start"), stop = $("compare-stop"), results = $("compare-results");
  const warning = $("compare-warning"), hint = $("compare-hint");
  let choices = [], cards = [], visit = 0, running, saving = false;

  const targets = () => selectors.map(select => choices.find(item => item.id === select.value));
  function validate() {
    if (!results.hidden) return;
    const [a, b] = targets();
    const missing = choices.filter(item => item.ready).length < 2;
    const external = [a, b].filter(target => target?.external);
    errorText("compare-error");
    warning.hidden = !external.length;
    warning.textContent = "외부 전송 대상 · " + external.map(item => item.name).join(", ");
    start.disabled = !a?.ready || !b?.ready || a === b || !question.value.trim();
    start.textContent = external.length ? "전송 내용 확인" : "비교 시작";
    hint.textContent = missing ? "모델 선택창에서 API 키를 연결해 두 가지 모델을 준비하세요."
      : a === b ? "서로 다른 모델을 선택하세요." : "선택한 답변만 새 대화로 저장합니다.";
  }

  function discard(card) {
    if (!card.id) return;
    const token = card.id;
    card.id = null;
    // Unreachable previews also expire on the server.
    request("compare", "DELETE", null, null, {"X-Sua-Comparison":token}).catch(() => {});
  }

  function reset() {
    cards.forEach(discard);
    cards = [];
    results.replaceChildren();
    results.hidden = true;
    dialog.classList.remove("has-results");
    dialog.querySelector(".compare-targets").hidden = false;
    dialog.querySelector(".compare-intro").hidden = false;
    question.readOnly = false;
    stop.hidden = true;
    start.hidden = false;
    validate();
  }

  async function open(text) {
    if (busy() || dialog.open) return;
    const current = ++visit;
    features.stopSpeech();
    choices = [];
    question.value = text;
    for (const select of selectors) select.replaceChildren();
    reset();
    dialog.showModal();
    dialog.scrollTop = 0;
    question.focus();
    try {
      const data = await models.comparisonChoices();
      if (visit !== current || !dialog.open) return;
      choices = data;
      const available = data.filter(item => item.ready);
      selectors.forEach((select, index) => {
        for (const item of data) {
          const suffix = item.ready ? "" : item.external ? " · 키 필요" : " · 사용 불가";
          const option = new Option(item.name + suffix, item.id);
          option.disabled = !item.ready;
          select.add(option);
        }
        select.value = available[index]?.id || "";
      });
      validate();
    } catch (error) {
      if (visit === current) errorText("compare-error", error.message);
    }
  }

  function confirm(targets, message) {
    const external = targets.filter(item => item.external);
    if (!external.length) return true;
    $("compare-recipients").textContent = external.map(item => item.name).join(" · ");
    $("compare-preview").textContent = message;
    review.returnValue = "";
    review.showModal();
    return new Promise(resolve => {
      review.onclose = () => {
        $("compare-preview").textContent = "";
        resolve(review.returnValue === "send");
      };
    });
  }

  function cardFor(target) {
    const node = $("compare-card").content.firstElementChild.cloneNode(true);
    const card = {node, target, text:"", status:node.querySelector(".compare-status"),
      output:node.querySelector(".compare-output"), copy:node.querySelector(".copy-result"),
      retry:node.querySelector(".compare-retry"), keep:node.querySelector(".compare-keep")};
    const title = node.querySelector(".compare-title");
    title.textContent = title.title = target.name;
    card.output.setAttribute("aria-label", target.name + " 답변");
    card.status.textContent = "대기 중";
    card.retry.onclick = () => run([card]);
    card.keep.onclick = () => keep(card);
    card.copy.onclick = async () => {
      try {
        await navigator.clipboard.writeText(card.text);
        hint.textContent = "답변을 복사했어요.";
      } catch { hint.textContent = "클립보드 권한을 확인해 주세요."; }
    };
    results.append(node);
    return card;
  }

  function controls() {
    start.hidden = Boolean(running);
    start.disabled = saving;
    stop.hidden = !running;
    for (const card of cards) {
      card.copy.disabled = !card.text;
      card.keep.disabled = !card.id || Boolean(running) || saving;
      card.retry.hidden = Boolean(card.id) || Boolean(running) || saving;
    }
  }

  async function generate(card, message, signal) {
    const since = performance.now();
    const elapsed = () => ((performance.now() - since) / 1000).toFixed(1) + "초";
    card.node.dataset.state = "running";
    card.text = "";
    card.copy.disabled = true;
    card.output.replaceChildren();
    card.status.textContent = "응답 준비 중";
    const tick = setInterval(() => { card.status.textContent = "생성 중 · " + elapsed(); }, 500);
    try {
      const response = await request("compare", "POST",
        {message, project_id:state.projectId, ...card.target.payload()}, signal);
      for await (const event of events(response)) {
        if (event.type === "error") throw new Error(event.detail);
        if (event.type === "token") {
          card.text += event.text;
          card.output.append(event.text);
        }
        if (event.type === "done") card.id = event.id;
      }
      if (!card.id) throw new Error("응답 연결이 끊겼어요.");
      if (signal.aborted) {
        discard(card);
        throw new Error();
      }
      card.node.dataset.state = "done";
      card.status.textContent = "완료 · " + elapsed();
      renderMarkdown(card.output, card.text);
      card.copy.disabled = false;
    } catch (error) {
      discard(card);
      card.node.dataset.state = signal.aborted ? "stopped" : "error";
      card.status.textContent = signal.aborted ? "중지됨" : "실패";
      if (!signal.aborted) card.output.append(el("div", "error", error.message));
    } finally { clearInterval(tick); }
  }

  async function run(retry) {
    if (running || saving || review.open) return;
    const current = visit, message = question.value.trim();
    const selected = retry ? retry.map(card => card.target) : targets();
    if (!await confirm(selected, message) || current !== visit || !dialog.open) return;
    if (!retry) {
      cards = selected.map(cardFor);
      dialog.classList.add("has-results");
      dialog.querySelector(".compare-targets").hidden = true;
      dialog.querySelector(".compare-intro").hidden = true;
      warning.hidden = true;
      question.readOnly = true;
      results.hidden = false;
      start.textContent = "다시 설정";
    }
    errorText("compare-error");
    const controller = running = new AbortController();
    controls();
    hint.textContent = "한 번에 한 모델씩 답변을 만들어요.";
    try {
      for (const card of retry || cards) {
        if (controller.signal.aborted || !dialog.open || current !== visit) {
          card.node.dataset.state = "stopped";
          card.status.textContent = "실행 안 함";
        } else await generate(card, message, controller.signal);
      }
    } finally {
      if (current === visit) {
        running = null;
        hint.textContent = "닫거나 다시 설정하면 비교 결과가 사라져요. 저장 기한은 30분입니다.";
        controls();
      }
    }
  }

  async function keep(card) {
    if (running || saving || !card.id) return;
    saving = true;
    controls();
    dialog.querySelector(".dismiss").disabled = true;
    try {
      const chat = await request("compare/save", "POST", {id:card.id});
      card.id = null;
      dialog.close();
      resetHistory();
      showTranscript(chat);
      card.target.choose();
      resizeInput();
      refresh("chats").catch(error => notice(error.message));
      toast("선택한 답변으로 새 대화를 열었어요.");
    } catch (error) {
      if (error.status === 409) card.id = null;
      if (dialog.open) errorText("compare-error", error.message);
      else notice(error.message);
    } finally {
      saving = false;
      dialog.querySelector(".dismiss").disabled = false;
      controls();
    }
  }

  $("compare-open").onclick = () => open(input.value);
  question.oninput = validate;
  for (const select of selectors) select.onchange = validate;
  $("compare-form").onsubmit = event => {
    event.preventDefault();
    if (running || saving || start.disabled) return;
    if (results.hidden) run();
    else { reset(); question.focus(); }
  };
  stop.onclick = () => running?.abort();
  dialog.oncancel = event => { if (saving) event.preventDefault(); };
  dialog.onclose = () => {
    visit++;
    running?.abort();
    running = null;
    reset();
    question.value = "";
  };
  return {open};
})();
