"use strict";

// Keep each unsent prompt in this page only, including the new-chat composer.
const drafts = new Map();
function switchDraft(id, projectId = state.projectId) {
  const from = state.current ?? "new:" + state.projectId;
  const to = id ?? "new:" + projectId;
  if (from === to) return;
  if (input.value) drafts.set(from, input.value);
  else drafts.delete(from);
  input.value = drafts.get(to) || "";
  drafts.delete(to);
}

let archivedView = false;
let matches = null, searchTimer, searchRequest;
const searchBox = $("search-box"), historyList = $("history");
const archiveButton = $("toggle-archive");

function resetHistory() {
  archivedView = false;
  searchBox.value = "";
  searchBox.hidden = true;
  $("toggle-search").setAttribute("aria-expanded", "false");
  updateHistory();
}

function updateHistory(delay = 0) {
  CSS.highlights?.delete("sua-search");
  clearTimeout(searchTimer);
  searchRequest?.abort();
  const q = searchBox.value.trim();
  if (!q) {
    matches = null;
    renderChats();
    return;
  }
  const controller = searchRequest = new AbortController();
  searchTimer = setTimeout(async () => {
    try {
      const result = await request("chats?q=" + encodeURIComponent(q), "GET", null, controller.signal);
      if (controller.signal.aborted) return;
      matches = result;
      renderChats();
    } catch (error) {
      if (!controller.signal.aborted) historyList.replaceChildren(el("p", "empty", error.message));
    }
  }, delay);
}

function matchLabel(tag, cls, text) {
  const query = searchBox.value.trim();
  const start = query ? text.toLowerCase().indexOf(query.toLowerCase()) : -1;
  if (start < 0) return el(tag, cls, text);
  const end = start + query.length;
  const node = el(tag, cls);
  node.append(text.slice(0, start), el("mark", "", text.slice(start, end)), text.slice(end));
  return node;
}

function revealMatch(chat, term) {
  const query = term.toLowerCase();
  const index = chat.messages.findIndex(m => m.content.toLowerCase().includes(query));
  revealTurn(index, term);
}

function revealTurn(index, term) {
  const query = term.toLowerCase();
  const turn = $("messages").children[index];
  if (!turn) return;
  // Highlight text nodes without rewriting code, lists or copy buttons.
  const content = turn.querySelector(".answer, .question-text");
  const nodes = document.createTreeWalker(content, NodeFilter.SHOW_TEXT);
  let first;
  CSS.highlights?.delete("sua-search");
  if (term && CSS.highlights) {
    const highlights = new Highlight();
    while (nodes.nextNode()) {
      const node = nodes.currentNode;
      const position = node.data.toLowerCase().indexOf(query);
      if (position < 0 || position + term.length > node.length) continue;
      const range = document.createRange();
      range.setStart(node, position);
      range.setEnd(node, position + term.length);
      highlights.add(range);
      first ??= range;
    }
    CSS.highlights.set("sua-search", highlights);
  }
  const rect = (first || turn).getBoundingClientRect();
  thread.scrollTop += rect.top - thread.getBoundingClientRect().top - thread.clientHeight / 3;
}

function renderChats() {
  archiveButton.setAttribute("aria-pressed", String(archivedView));
  archiveButton.title = archivedView ? "최근 대화로 돌아가기" : "보관된 대화";
  archiveButton.setAttribute("aria-label", archiveButton.title);
  $("history-title").textContent = archivedView ? "보관된 대화" : "최근 대화";
  const visible = (matches || state.chats).filter(chat =>
    (chat.project_id ?? null) === state.projectId && Boolean(chat.archived) === archivedView);
  const list = document.createDocumentFragment();
  const day = date => Date.UTC(date.getFullYear(), date.getMonth(), date.getDate());
  const today = day(new Date());
  const grouped = visible.length > 3 || visible.some(c => c.pinned);
  let previous = "";
  for (const chat of visible) {
    const stamp = new Date(chat.updated_at);
    const age = (today - day(stamp)) / 86400000;
    const label = chat.pinned ? "고정됨" : age <= 0 ? "오늘" : age === 1 ? "어제" :
      age < 7 ? "지난 7일" : stamp.toLocaleDateString("ko-KR", {year:"numeric", month:"long"});
    if (grouped && label !== previous) {
      const heading = el("h3", "history-date", label);
      if (chat.pinned) heading.prepend(icon("pin"));
      list.append(heading);
      previous = label;
    }
    const row = el("div", "row");
    const button = el("button", "open-chat");
    button.append(matchLabel("span", "", chat.title));
    if (chat.snippet) button.append(matchLabel("small", "match", chat.snippet));
    button.title = chat.title + "\n" + stamp.toLocaleString("ko-KR");
    button.onclick = () => openChat(chat.id, chat.snippet ? searchBox.value.trim() : "");
    if (chat.id === state.current) {
      row.classList.add("selected");
      button.setAttribute("aria-current", "true");
    }
    const more = iconButton("dots", "대화 관리", () => chatOptions(chat, more));
    more.classList.add("chat-more");
    more.setAttribute("aria-controls", "chat-options");
    more.setAttribute("aria-expanded", "false");
    row.append(button, more);
    list.append(row);
  }
  if (!list.childElementCount) {
    const hint = matches ? "일치하는 대화가 없어요." : archivedView ? "보관된 대화가 없어요." : "아직 대화가 없어요.";
    list.append(el("p", "empty", hint));
  }
  historyList.replaceChildren(list);
}

$("toggle-search").onclick = () => {
  searchBox.hidden = !searchBox.hidden;
  $("toggle-search").setAttribute("aria-expanded", String(!searchBox.hidden));
  if (searchBox.hidden) {
    searchBox.value = "";
    updateHistory();
    $("toggle-search").focus();
  } else searchBox.focus();
};
searchBox.oninput = () => updateHistory(140);
archiveButton.onclick = () => {
  archivedView = !archivedView;
  historyList.scrollTop = 0;
  renderChats();
};

async function changeChat(chat, change) {
  const updated = await request("chats/" + chat.id, "PATCH", change);
  if (state.current === chat.id) $("chat-title").textContent = updated.title;
  if (updated.archived !== chat.archived && updated.archived && state.current === chat.id) newChat();
  await refresh("chats");
}

function renameChat(chat) {
  const dialog = $("rename"), field = $("rename-title");
  field.value = chat.title;
  errorText("rename-error");
  dialog.showModal();
  field.select();
  $("rename-form").onsubmit = async event => {
    event.preventDefault();
    const title = field.value.trim();
    if (!title) return errorText("rename-error", "대화 제목을 입력해 주세요.");
    $("save-title").disabled = field.readOnly = true;
    try {
      await changeChat(chat, {title});
      dialog.close();
    } catch (error) { errorText("rename-error", error.message); }
    finally { $("save-title").disabled = field.readOnly = false; }
  };
}

// Read the selected transcript, never the DOM of another open conversation.
// Source excerpts stay in the library. Export just the names and ordinals.
async function downloadChat(id) {
  const chat = await request("chats/" + id);
  const rows = ["# " + chat.title];
  for (const message of chat.messages) {
    rows.push(message.role === "user" ? "## 나" : "## 수아", message.content);
    if (message.sources?.length) {
      rows.push("### 참고 자료", message.sources.map((s, i) =>
        "- [" + (s.ordinal ?? i + 1) + "] " + s.name).join("\n"));
    }
  }
  downloadText(chat.title, rows.join("\n\n") + "\n", "markdown");
}

function downloadText(title, content, format) {
  const code = format === "code";
  const blob = new Blob([content], {type:code ? "text/plain;charset=utf-8" : "text/markdown;charset=utf-8"});
  const link = el("a");
  link.href = URL.createObjectURL(blob);
  link.download = "수아 - " + title.replace(/[<>:"/\\|?*\u0000-\u001f]/g, "_").slice(0, 80) + (code ? ".txt" : ".md");
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 30000);
}

const menu = $("chat-options");
let anchor;
function chatOptions(chat, button) {
  if (!chat || busy()) return;
  anchor = button;
  $("search-in-chat").hidden = chat.id !== state.current;
  button.setAttribute("aria-expanded", "true");
  menu.querySelector("#pin-chat span").textContent = chat.pinned ? "고정 해제" : "상단 고정";
  menu.querySelector("#archive-chat span").textContent = chat.archived ? "최근 대화로 복원" : "대화 보관";
  const actions = {
    "pin-chat": async () => {
      await changeChat(chat, {pinned:!chat.pinned});
      if (!chat.pinned) historyList.scrollTop = 0;
      toast(chat.pinned ? "고정을 해제했어요." : "최근 대화 상단에 고정했어요.");
    },
    "rename-chat": () => renameChat(chat),
    "search-in-chat": () => chatContext.open(),
    "move-chat": () => projects.move(chat),
    "export-chat": () => downloadChat(chat.id),
    "archive-chat": async () => {
      await changeChat(chat, {archived:!chat.archived});
      toast(chat.archived ? "최근 대화로 복원했어요." : "대화를 보관했어요.");
    },
    "delete-chat": () => confirmRemoval("chats", chat, "대화")
  };
  for (const [id, action] of Object.entries(actions)) {
    $(id).onclick = async () => {
      menu.hidePopover();
      try { await action(); }
      catch (error) { toast(error.message); }
    };
  }
  menu.showPopover();
  const box = button.getBoundingClientRect();
  const rightmost = innerWidth - menu.offsetWidth - 8;
  menu.style.left = Math.max(8, Math.min(box.right - menu.offsetWidth, rightmost)) + "px";
  menu.style.top = (box.bottom + menu.offsetHeight + 12 < innerHeight ?
    box.bottom + 4 : Math.max(8, box.top - menu.offsetHeight - 4)) + "px";
  $("pin-chat").focus({preventScroll:true});
}
menu.onbeforetoggle = event => {
  if (event.newState === "closed") anchor?.setAttribute("aria-expanded", "false");
};
function closeMenu() {
  if (menu.matches(":popover-open")) menu.hidePopover();
}
historyList.addEventListener("scroll", closeMenu);
window.addEventListener("resize", closeMenu);
$("current-options").onclick = () => chatOptions(state.chats.find(c => c.id === state.current), $("current-options"));
$("quick-new").onclick = newChat;
$("connection").onclick = () => $("model-info").click();
$("shortcuts").onclick = () => $("key-guide").showModal();

// Fork only completed pairs, preserving the original and its later turns.
// A retry is always an ordinary chat request and never executes a tool.
async function branch(count, question) {
  if (busy() || !state.current) return;
  state.loading = true;
  resizeInput();
  try {
    const chat = await request("chats/" + state.current + "/fork", "POST", {count, project_id:state.projectId});
    resetHistory();
    // An immediate edit/retry must not silently broaden the document scope.
    showTranscript(chat, Boolean(question));
    toast("원본을 남기고 새 대화로 이어가요.");
  } catch (error) {
    notice(error.message);
    return;
  } finally {
    state.loading = false;
    resizeInput();
  }
  if (question) {
    input.value = question;
    resizeInput();
    $("composer").requestSubmit();
  } else refresh("chats").catch(error => notice(error.message));
  input.focus();
}

function addBranchActions(actions, pair) {
  if (!pair.question.startsWith("[작업] ") && pair.question.length <= input.maxLength) {
    const retry = iconButton("retry", "새 대화에서 다시 답변 받기", () => branch(pair.index - 1, pair.question));
    retry.classList.add("retry-answer");
    actions.append(retry);
    const compare = iconButton("compare", "이 질문으로 답변 비교", () => comparison.open(pair.question));
    compare.classList.add("compare-answer");
    actions.append(compare);
  }
  const fork = iconButton("fork", "여기까지 복사해 새 대화 시작", () => branch(pair.index + 1));
  fork.classList.add("fork-chat");
  actions.append(fork);
}

function editQuestion(index, text) {
  if (busy()) return;
  const dialog = $("edit-question"), field = $("edited-question");
  field.value = text;
  errorText("question-error");
  dialog.showModal();
  field.focus();
  field.setSelectionRange(text.length, text.length);
  $("edit-question-form").onsubmit = event => {
    event.preventDefault();
    const message = field.value.trim();
    if (!message) return errorText("question-error", "질문을 입력해 주세요.");
    dialog.close();
    branch(index, message);
  };
}

document.addEventListener("keydown", event => {
  if (event.defaultPrevented || event.isComposing || document.querySelector("dialog[open]")) return;
  const ctrl = event.ctrlKey || event.metaKey;
  if (ctrl && event.code === "KeyK") {
    event.preventDefault();
    closeMenu();
    newChat();
  } else if (ctrl && event.shiftKey && event.code === "KeyF") {
    event.preventDefault();
    sidebar(true);
    if (searchBox.hidden) $("toggle-search").click();
    searchBox.select();
  } else if (ctrl && event.code === "Slash") {
    event.preventDefault();
    $("shortcuts").click();
  } else if (event.key === "Escape" && !document.querySelector(":popover-open")) {
    if (document.activeElement === searchBox) $("toggle-search").click();
    else if (document.body.classList.contains("open")) $("collapse").click();
    else state.request?.abort();
  }
});
