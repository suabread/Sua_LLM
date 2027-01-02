"use strict";

const $ = id => document.getElementById(id);
const input = $("prompt"), thread = $("thread"), send = $("send");
const mobile = matchMedia("(max-width: 800px)");
const compactSplit = matchMedia("(max-width: 1340px)");
const state = {chats: [], documents: [], memories: [], current: null, projectId: null, request: null, loading: false};

function el(tag, cls, text) {
  const node = document.createElement(tag);
  if (cls) node.className = cls;
  if (text != null) node.textContent = text;
  return node;
}

function icon(id) {
  const ns = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(ns, "svg");
  const use = document.createElementNS(ns, "use");
  use.setAttribute("href", "#" + id);
  svg.setAttribute("aria-hidden", "true");
  svg.append(use);
  return svg;
}

function iconButton(id, label, action) {
  const b = el("button", "icon small");
  b.type = "button";
  b.title = label;
  b.setAttribute("aria-label", label);
  b.append(icon(id));
  b.onclick = action;
  return b;
}

async function request(path, method = "GET", data, signal, headers = {}) {
  let response;
  try {
    response = await fetch("/api/" + path, {
      method, signal, cache: "no-store",
      headers: data ? {"Content-Type": "application/json", ...headers} : headers,
      body: method === "GET" || data == null ? undefined : JSON.stringify(data)
    });
  } catch (error) {
    if (signal?.aborted) throw error;
    throw new Error("로컬 서버와 연결할 수 없어요. 서버가 실행 중인지 확인해 주세요.");
  }
  if (!response.ok) {
    const {detail} = await response.json().catch(() => ({}));
    const error = new Error(typeof detail === "string" ? detail : "요청에 실패했어요. (" + response.status + ")");
    error.status = response.status;
    throw error;
  }
  if (path === "chat" || (path === "compare" && method === "POST")) return response;
  if (path === "speak") return response.blob();
  if (method !== "DELETE" && response.status !== 204) return response.json();
}

let toastTimer;
function toast(text) {
  $("toast").textContent = text;
  $("toast").hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => $("toast").hidden = true, 2300);
}

function notice(message = "", showRuntime = false) {
  const box = $("notice");
  box.hidden = !message;
  box.replaceChildren(message);
  if (message) {
    if (showRuntime && !$("runtime-panel").hidden) {
      const settings = el("button", "", "실행 장치 확인");
      settings.onclick = () => $("model-info").click();
      box.append(settings);
    }
    const close = el("button", "", "닫기");
    close.onclick = () => notice();
    box.append(close);
  }
}

function renderStatus(s) {
  $("model-name").textContent = s.model;
  $("model-state").textContent = s.ready ? "사용 가능" : "확인 필요";
  $("model-state").classList.toggle("ready", s.ready);
  $("specs").replaceChildren(
    el("dt", "", "수아 버전"), el("dd", "", s.version || "확인 중"),
    el("dt", "", "모델"), el("dd", "", s.model),
    el("dt", "", "실행 장치"), el("dd", "", s.device || "확인 중"),
    el("dt", "", "문서 검색"), el("dd", "", s.embedding ? "의미 + 키워드" : "키워드")
  );
  if (s.runtime?.context) {
    $("specs").append(el("dt", "", "문맥 한도"), el("dd", "", s.runtime.context.toLocaleString("ko-KR") + "토큰"));
  }
  $("model-detail").textContent = s.detail;
  $("model-detail").hidden = Boolean(s.runtime && s.ready);
}

function drawer() {
  return mobile.matches || (compactSplit.matches && !$("notebook").hidden);
}
function sidebar(open) {
  const floating = drawer();
  document.body.classList.toggle("open", floating && open);
  document.body.classList.toggle("closed", !floating && !open);
  $("workspace").inert = $("notebook").inert = floating && open;
  $("backdrop").hidden = !floating || !open;
}
$("expand").onclick = () => { sidebar(true); $("collapse").focus(); };
$("collapse").onclick = () => { sidebar(false); $("expand").focus(); };
$("backdrop").onclick = $("collapse").onclick;
mobile.onchange = compactSplit.onchange = () => sidebar(!drawer());
document.querySelectorAll(".dismiss").forEach(b => b.onclick = () => b.closest("dialog").close());

const settings = $("settings"), settingsForm = $("settings-form");
const hints = {
  ask: "수아가 기억할 내용을 제안하면 직접 확인한 뒤 저장할 수 있어요.",
  auto: "내가 말한 취향과 ‘기억해 줘’라고 요청한 내용 중 일부를 바로 저장해요. 저장 직후 취소할 수 있어요.",
  off: "대화에서 기억을 찾지 않아요. ‘내 기억’에서 직접 추가할 수 있어요."
};
function errorText(id, text = "") {
  $(id).textContent = text;
  $(id).hidden = !text;
}
function settingsBusy(busy) {
  $("settings-fields").disabled = $("reset-settings").disabled = $("save-settings").disabled = busy;
}
function describeSettings() {
  $("instruction-count").textContent = $("instructions").value.length + " / 600자";
  $("memory-hint").textContent = hints[settingsForm.elements.namedItem("memory_mode").value];
}
settingsForm.oninput = describeSettings;
let settingsVisit = 0;
$("open-settings").onclick = async () => {
  const visit = ++settingsVisit;
  settingsBusy(true);
  settingsForm.reset();
  describeSettings();
  errorText("settings-error");
  $("settings-status").textContent = "설정을 불러오고 있어요.";
  settings.showModal();
  settings.scrollTop = 0;
  try {
    const values = await request("settings");
    if (visit !== settingsVisit) return;
    for (const name of ["tone", "length", "memory_mode"]) {
      settingsForm.elements.namedItem(name).value = values[name];
    }
    $("instructions").value = values.instructions;
    $("use-memories").checked = values.use_memories;
    describeSettings();
    settingsBusy(false);
  } catch (error) {
    if (visit === settingsVisit) errorText("settings-error", error.message + " 설정을 다시 열어 주세요.");
  } finally {
    if (visit === settingsVisit) $("settings-status").textContent = "";
  }
};
$("reset-settings").onclick = () => {
  settingsForm.reset();
  describeSettings();
  errorText("settings-error");
  $("settings-status").textContent = "저장하면 기본값을 적용해요.";
};
settingsForm.onsubmit = async event => {
  event.preventDefault();
  if ($("settings-fields").disabled) return;
  const visit = settingsVisit;
  const data = Object.fromEntries(new FormData(settingsForm));
  data.instructions = $("instructions").value.trim();
  data.use_memories = $("use-memories").checked;
  settingsBusy(true);
  $("settings-status").textContent = "저장 중…";
  errorText("settings-error");
  try {
    await request("settings", "PUT", data);
    if (visit !== settingsVisit) return;
    settings.close();
    toast("다음 메시지부터 설정을 적용해요.");
  } catch (error) {
    if (visit === settingsVisit) errorText("settings-error", error.message);
  } finally {
    if (visit === settingsVisit) {
      settingsBusy(false);
      $("settings-status").textContent = "";
    }
  }
};

function copyButton(text) {
  return iconButton("copy", "복사", async () => {
    try { await navigator.clipboard.writeText(text); toast("복사했어요."); }
    catch { toast("클립보드 권한을 확인해 주세요."); }
  });
}

function makeReply(tag) {
  const turn = el("article", "turn");
  turn.setAttribute("aria-label", "수아");
  const logo = icon("brand");
  logo.classList.add("mark");
  const reply = el("div", "reply");
  const label = el("div", "reply-model", models.label(tag));
  if (tag) turn.dataset.modelTag = tag;
  if (tag && !tag.startsWith("local:")) label.classList.add("external");
  label.hidden = !tag;
  const answer = el("div", "answer pending");
  const waiting = el("span", "waiting");
  waiting.setAttribute("role", "status");
  reply.append(label, answer);
  turn.append(logo, reply);
  $("messages").append(turn);
  return {
    identify(actual) {
      if (!actual) return;
      turn.dataset.modelTag = actual;
      label.textContent = models.label(actual);
    },
    waiting(text) {
      if (!answer.childNodes.length) {
        answer.append(waiting);
      }
      waiting.textContent = text;
    },
    append(text) {
      if (!text) return;
      waiting.remove();
      answer.append(text);
    },
    finish(text, sources = [], memory, pair, recalled, earlier, review, conflicts) {
      answer.classList.remove("pending");
      renderMarkdown(answer, text);
      if (sources?.length) evidence.references(reply, answer, sources);
      if (review) showReview(reply, review);
      if (conflicts?.length) chatContext.disputes(reply, conflicts);
      if (earlier?.length) chatContext.references(reply, earlier);
      if (recalled?.length) showRecalled(reply, recalled);
      if (text) {
        const actions = el("div", "reply-actions");
        actions.append(copyButton(text), notes.button(text, "markdown", pair?.question));
        for (const snippet of answer.querySelectorAll(".snippet")) {
          const header = snippet.querySelector("header");
          const language = header.querySelector("span").textContent;
          const markdown = /^(md|markdown)$/i.test(language);
          header.insertBefore(notes.button(snippet.querySelector("pre").textContent,
            markdown ? "markdown" : "code", markdown ? pair?.question : language), header.lastElementChild);
        }
        features.addActions(actions, text, pair);
        if (pair) {
          addBranchActions(actions, pair);
          chatContext.decorate(pair, text, turn.dataset.modelTag);
        }
        reply.append(actions);
      }
      if (memory) showMemoryCard(reply, memory);
    }
  };
}

function showReview(reply, report) {
  const box = el("details", "review-notes");
  const warn = report.corrections.length || report.invalid_sources.length;
  box.open = Boolean(warn);
  box.classList.toggle("review-warning", box.open);
  box.append(el("summary", "", warn ? "확인이 필요한 항목이 있어요" : "답변 검토 내역"));
  box.append(el("p", "", "같은 로컬 모델이 초안을 다시 읽고 답변했어요. 내용이 틀릴 수 있습니다."));
  if (report.equations) {
    box.append(el("p", "", "한 줄로 적힌 등식 " + report.equations + "개를 로컬 계산기로 다시 계산했어요."));
  }
  for (const corrected of report.corrections) box.append(el("code", "", corrected));
  if (report.invalid_sources.length) {
    box.append(el("p", "", "참고 자료에 없는 번호가 있어요. " + report.invalid_sources.join(", ")));
  }
  reply.append(box);
}

function userMessage(text) {
  const node = el("article", "turn user");
  node.setAttribute("aria-label", "나");
  const index = $("messages").childElementCount;
  const actions = el("div", "question-actions");
  actions.append(copyButton(text));
  if (!text.startsWith("[작업] ") && text.length <= input.maxLength) {
    const edit = iconButton("pen", "질문 수정", () => editQuestion(index, text));
    edit.classList.add("edit-question");
    actions.append(edit);
  }
  node.append(el("div", "question-text", text), actions);
  $("messages").append(node);
}

function atBottom() {
  return thread.scrollHeight - thread.clientHeight - thread.scrollTop < 55;
}
function jump() { thread.scrollTop = thread.scrollHeight; $("jump").hidden = true; }
$("jump").onclick = jump;
thread.onscroll = () => $("jump").hidden = atBottom();

function showChat(id, title) {
  state.current = id;
  $("current-options").hidden = !id;
  $("workspace").classList.remove("welcome");
  $("chat-title").textContent = title;
  thread.hidden = false;
}

function busy() {
  if (state.voiceBusy) {
    toast("음성 입력을 마친 후 이동해 주세요.");
    return true;
  }
  if (state.request) toast("응답 생성을 중지한 후 이동해 주세요.");
  return Boolean(state.request || state.loading);
}
function newChat() {
  startChat(state.projectId);
}
function startChat(projectId) {
  if (busy()) return;
  models.resetRemote();
  evidence.reset();
  features.stopSpeech();
  switchDraft(null, projectId);
  projects.activate(projectId);
  state.current = null;
  chatContext.reset();
  $("messages").replaceChildren();
  $("workspace").classList.add("welcome");
  $("chat-title").textContent = "새 대화";
  thread.hidden = $("jump").hidden = $("current-options").hidden = true;
  resetHistory();
  notice();
  resizeInput();
  if (drawer()) sidebar(false);
  input.focus();
}
$("new-chat").onclick = newChat;

function showTranscript(chat, keepSelection = false) {
  if ((chat.project_id ?? null) !== state.projectId) {
    refresh("chats").catch(error => notice(error.message));
    throw new Error("대화의 프로젝트가 바뀌었어요. 새 위치에서 다시 열어 주세요.");
  }
  CSS.highlights?.delete("sua-search");
  if (!keepSelection && state.current !== chat.id) evidence.reset();
  features.stopSpeech();
  switchDraft(chat.id);
  chatContext.reset(chat.context);
  $("messages").replaceChildren();
  for (const [index, m] of chat.messages.entries()) {
    if (m.role === "user") userMessage(m.content);
    else {
      const previous = chat.messages[index - 1];
      const pair = previous?.role === "user" ?
        {chat_id:chat.id, index, question:previous.content} : null;
      makeReply(m.model_tag).finish(m.content, m.sources, null, pair);
    }
  }
  notice();
  showChat(chat.id, chat.title);
  renderChats();
  jump();
}

async function openChat(id, term = "") {
  if (busy()) return;
  if (drawer()) sidebar(false);
  state.loading = true;
  resizeInput();
  try {
    const chat = await request("chats/" + id);
    models.resetRemote();
    showTranscript(chat);
    if (term) revealMatch(chat, term);
    if (chat.archived) toast("메시지를 보내면 최근 대화로 복원돼요.");
  } catch (error) { notice(error.message); }
  finally { state.loading = false; resizeInput(); }
}

const lastRefresh = {};
async function refresh(kind) {
  const pending = request(kind);
  lastRefresh[kind] = pending;
  const data = await pending;
  if (pending !== lastRefresh[kind]) return;
  state[kind] = data;
  if (kind === "chats") updateHistory();
  else {
    if (kind === "memories") {
      for (const entry of $("messages").querySelectorAll(".recalled li[data-id]")) {
        if (!data.some(m => m.id === entry.dataset.id && m.content === entry.textContent)) {
          entry.textContent = unavailableMemory;
          delete entry.dataset.id;
        }
      }
      const saved = $("messages").querySelector('.memory-card[data-status="saved"]');
      if (saved?.dataset.id && !data.some(item => item.id === saved.dataset.id &&
          item.content === saved.querySelector(".memory-value")?.textContent)) saved.remove();
    }
    $(kind === "documents" ? "document-count" : "memory-count").textContent = state[kind].length;
    if ($("library").open && kind === activeKind) renderLibrary();
  }
}

// The server streams one JSON value per line. Keep incomplete UTF-8 characters
// and records between chunks, including the final record without a newline.
async function* events(response) {
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let rest = "";
  try {
    while (true) {
      const {value, done} = await reader.read();
      rest += decoder.decode(value, {stream: !done});
      const lines = rest.split("\n");
      rest = done ? "" : lines.pop();
      for (const line of lines) if (line.trim()) yield JSON.parse(line);
      if (done) return;
    }
  } finally { reader.releaseLock(); }
}

function resizeInput() {
  input.style.height = "auto";
  input.style.height = input.scrollHeight + "px";
  $("counter").textContent = input.value.length + "/4000";
  $("counter").hidden = input.value.length < 3300;
  send.disabled = state.loading || state.voiceBusy || (!state.request && !input.value.trim());
}
function setRequest(controller) {
  state.request = controller;
  $("workspace").classList.toggle("generating", Boolean(controller));
  send.classList.toggle("streaming", Boolean(controller));
  send.replaceChildren(icon(controller ? "stop" : "up"));
  send.title = controller ? "응답 중지" : "보내기";
  send.setAttribute("aria-label", send.title);
  resizeInput();
}
async function submit(event) {
  event.preventDefault();
  if (state.request) return state.request.abort();
  const message = input.value.trim();
  if (!message || state.loading || state.voiceBusy) return;
  const selection = await models.confirm(message);
  if (!selection || input.value.trim() !== message || state.loading || state.request) return;
  features.stopSpeech();
  const controller = new AbortController();
  const data = {chat_id:state.current, project_id:state.projectId, message, ...selection,
    ...evidence.payload(selection.remote)};
  const originalTitle = $("chat-title").textContent;
  let text = "", sources = [], started = false, complete = false, memory, recalled, earlier, review, conflicts, phase;
  const before = $("messages").childElementCount;
  if (state.current && !data.remote && !data.document_ids) {
    data.history_count = before;
    data.context_revision = chatContext.revision();
  }
  input.value = "";
  notice();
  setRequest(controller);
  showChat(state.current, state.current ? originalTitle : Array.from(message.replace(/\s+/g, " ")).slice(0, 40).join(""));
  userMessage(message);
  let activeModel = models.tag();
  const reply = makeReply(activeModel);
  const clock = performance.now();
  const startupTimer = setInterval(() => {
    const elapsed = Math.floor((performance.now() - clock) / 1000);
    let progress = (phase || models.progress(activeModel)) + " · " + elapsed + "초";
    if (!selection.remote && elapsed >= 30 && !$("runtime-panel").hidden) {
      progress += " · 오래 걸리면 중지한 뒤 로컬 AI에서 실행 장치를 확인하세요.";
    }
    reply.waiting(progress);
  }, 1000);
  jump();
  try {
    const response = await request("chat", "POST", data, controller.signal);
    for await (const event of events(response)) {
      if (event.type === "error") throw new Error(event.detail);
      if (event.type === "phase") {
        phase = event.phase === "draft" ? "1/2 · 초안을 작성하고 있어요" : "2/2 · 조건과 답변을 다시 확인하고 있어요";
        reply.waiting(phase);
      }
      if (event.type === "start") {
        started = true;
        activeModel = event.model_tag || activeModel;
        reply.identify(event.model_tag);
        $("messages").querySelector(".memory-card")?.remove();
        showChat(event.chat_id, $("chat-title").textContent);
        if (!data.chat_id || archivedView) resetHistory();
        sources = event.sources;
        refresh("chats").catch(error => notice(error.message));
      }
      if (event.type === "token") {
        clearInterval(startupTimer);
        const following = atBottom();
        text += event.text;
        reply.append(event.text);
        if (following) jump();
      }
      if (event.type === "done") {
        complete = true;
        memory = event.memory;
        recalled = event.recalled;
        earlier = event.earlier;
        review = event.review;
        conflicts = event.conflicts;
      }
    }
    if (!complete) throw new Error("응답 연결이 종료됐어요.");
  } catch (error) {
    if (!controller.signal.aborted) notice(error.message, !selection.remote);
    if (!started) {
      const messages = $("messages");
      while (messages.childElementCount > before) messages.lastElementChild.remove();
      if (!state.current) {
        $("workspace").classList.add("welcome");
        $("chat-title").textContent = originalTitle;
        thread.hidden = true;
      }
      if (!input.value) input.value = message;
    } else {
      text = (text + (controller.signal.aborted ? " [응답 중지]" : " [응답 실패]")).trim();
    }
  } finally {
    clearInterval(startupTimer);
    const following = atBottom();
    if (started) {
      const pair = {chat_id:state.current, index:before + 1, question:message};
      reply.finish(text, sources, memory, pair, recalled, earlier, review, conflicts);
    }
    setRequest(null);
    if (following) jump();
    refresh("chats").catch(error => notice(error.message));
  }
}
$("composer").onsubmit = submit;
input.oninput = resizeInput;
input.onkeydown = event => {
  if (event.key === "Enter" && !event.isComposing && event.keyCode !== 229 && !event.shiftKey) {
    event.preventDefault();
    if (!state.request) $("composer").requestSubmit();
  }
};

// This list lives only in the current view. Never add personal facts to the transcript.
const unavailableMemory = "수정되거나 삭제된 기억입니다.";
function showRecalled(reply, items) {
  const details = el("details", "recalled"), list = el("ul");
  details.append(el("summary", "", "모델에 전달한 기억 " + items.length + "개"), list);
  const manage = el("button", "manage-memory", "기억 관리");
  manage.onclick = () => openLibrary("memories");
  details.append(manage);
  details.ontoggle = async () => {
    list.replaceChildren();
    if (!details.open) return;
    try {
      const current = await request("memories");
      if (!details.open || !details.isConnected) return;
      const rows = items.map(item => {
        const present = current.some(m => m.id === item.id && m.content === item.content);
        const row = el("li", "", present ? item.content : unavailableMemory);
        if (present) row.dataset.id = item.id;
        return row;
      });
      list.replaceChildren(...rows);
    } catch {
      list.textContent = "기억을 확인할 수 없어요. 닫고 다시 열어 주세요.";
    }
  };
  reply.append(details);
}

function showMemoryCard(reply, memory) {
  const titles = {
    suggest: "이 내용을 기억할까요?",
    saved: "내 기억에 저장했어요.",
    full: "기억이 가득 차서 저장하지 못했어요.",
    conflict: "기존 기억과 달라서 저장하지 않았어요.",
    failed: "기억을 저장하지 못했어요."
  };
  if (!Object.hasOwn(titles, memory.status) || !reply.isConnected) return;
  const card = el("section", "memory-card");
  card.dataset.status = memory.status;
  const heading = el("div", "memory-head");
  const close = iconButton("close", "기억 안내 닫기", () => card.remove());
  close.classList.add("dismiss-memory");
  heading.append(icon("memory"), el("strong", "", titles[memory.status]), close);
  const actions = el("div", "memory-actions");
  const error = el("div", "error");
  error.setAttribute("role", "alert");
  error.hidden = true;
  card.append(heading);
  const manage = el("button", "manage-memory", "기억 관리");
  manage.onclick = () => openLibrary("memories");
  actions.append(manage);

  function action(cls, label, handler) {
    const button = el("button", cls, label);
    button.onclick = async () => {
      error.hidden = true;
      button.disabled = close.disabled = manage.disabled = true;
      try {
        await handler();
      } catch (e) {
        error.textContent = e.message;
        error.hidden = false;
      } finally {
        button.disabled = close.disabled = manage.disabled = false;
      }
    };
    actions.append(button);
  }

  if (memory.status === "suggest") {
    const candidate = el("textarea", "memory-candidate");
    candidate.value = memory.content;
    candidate.maxLength = 300;
    candidate.rows = 2;
    candidate.setAttribute("aria-label", "저장할 기억 수정");
    card.append(candidate);
    action("primary accept-memory", "기억 저장", async () => {
      const content = candidate.value.trim();
      if (!content) throw new Error("기억할 내용을 입력해 주세요.");
      candidate.readOnly = true;
      try {
        const saved = await request("memories", "POST", {content});
        if (card.isConnected) {
          card.remove();
          showMemoryCard(reply, {status:"saved", ...saved});
        } else await refresh("memories");
      } finally { candidate.readOnly = false; }
    });
  } else {
    if (memory.content) card.append(el("div", "memory-value", memory.content));
    if (memory.status === "saved") {
      card.dataset.id = memory.id || "";
      if (memory.id && memory.content) {
        action("undo-memory", "저장 취소", async () => {
          // A memory may have been edited or deleted since this message arrived.
          const latest = await request("memories");
          if (latest.some(item => item.id === memory.id && item.content === memory.content)) {
            await request("memories/" + memory.id, "DELETE");
            toast("기억 저장을 취소했어요.");
          } else toast("이미 수정하거나 삭제한 기억이에요.");
          card.remove();
          await refresh("memories");
        });
      }
      refresh("memories").catch(e => notice(e.message));
    }
  }
  card.append(error, actions);
  reply.append(card);
}

function editMemory(item) {
  const dialog = $("edit-memory"), text = $("edit-content");
  text.value = item.content;
  text.oninput = () => $("edit-count").textContent = text.value.length + " / 300자";
  text.oninput();
  errorText("edit-error");
  dialog.showModal();
  text.focus();
  $("edit-form").onsubmit = async event => {
    event.preventDefault();
    const content = text.value.trim();
    if (!content) return errorText("edit-error", "기억할 내용을 입력해 주세요.");
    $("save-edit").disabled = text.readOnly = true;
    try {
      await request("memories/" + item.id, "PUT", {content});
      dialog.close();
      await refresh("memories");
    } catch (error) {
      if (dialog.open) errorText("edit-error", error.message);
      else libraryError(error.message);
    } finally { $("save-edit").disabled = text.readOnly = false; }
  };
}

let activeKind;
const library = $("library"), field = $("content"), file = $("file");
function libraryError(message = "") {
  $("library-error").hidden = !message;
  $("library-error").textContent = message;
}
function updateLimit() {
  $("item-limit").textContent = field.value.length.toLocaleString("ko-KR") + " / " + field.maxLength.toLocaleString("ko-KR") + "자";
}
field.oninput = updateLimit;

function confirmRemoval(kind, item, label) {
  if (kind === "documents" && state.request) return libraryError("응답이 끝난 후 문서를 삭제해 주세요.");
  if (kind === "chats" && busy()) return;
  const dialog = $("confirmation");
  $("confirm-title").textContent = label + " 삭제";
  const name = item.title || item.name || item.content;
  $("confirm-text").textContent = "‘" + name.slice(0, 64) + (name.length > 64 ? "…" : "") + "’ 항목을 삭제할까요? 삭제한 내용은 복구할 수 없어요.";
  if (kind !== "chats") $("confirm-text").append(" 이미 작성한 대화 내용은 남아 있어요.");
  dialog.returnValue = "";
  dialog.onclose = async () => {
    if (dialog.returnValue !== "delete") return;
    try {
      await request(kind + "/" + item.id, "DELETE");
      if (kind === "chats") {
        if (state.current === item.id) newChat();
        drafts.delete(item.id);
      }
      if (kind === "documents") {
        projects.reload().catch(error => notice(error.message));
        evidence.removed(item.id);
        for (const node of $("messages").querySelectorAll(".source")) {
          if (node.dataset.docId !== item.id) continue;
          const details = node.parentElement;
          node.remove();
          const remaining = details.childElementCount - 1;
          if (remaining) details.firstElementChild.textContent = "참고 자료 " + remaining + "개";
          else details.remove();
        }
      }
      await refresh(kind);
    } catch (error) { (library.open ? libraryError : notice)(error.message); }
  };
  dialog.showModal();
}

function removeButton(kind, item) {
  const label = kind === "memories" ? "기억" : "문서";
  const button = iconButton("delete", label + " 삭제", () => confirmRemoval(kind, item, label));
  button.classList.add("remove");
  return button;
}

document.addEventListener("DOMContentLoaded", () => {
  resizeInput();
  refreshStatus();
  for (const key of ["chats", "memories", "documents"]) refresh(key).catch(error => notice(error.message));
});
