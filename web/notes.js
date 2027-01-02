"use strict";

// The editor is independent of the active chat. Only an explicit save writes
// to the database. A note opened from a reply starts as an unsaved copy.
const notes = (() => {
  const panel = $("notebook"), title = $("note-title"), editor = $("note-content");
  const format = $("note-format"), preview = $("note-preview"), library = $("notes-library");
  const instruction = $("revision-instruction"), review = $("revision-review");
  const standalone = matchMedia("(max-width: 900px)");
  const blank = {title:"", content:"", format:"markdown"};
  let base = blank, saving = false, generation = null, sidebarWasClosed = false;
  const size = text => Array.from(text).length;
  const localTime = stamp => new Date(stamp).toLocaleString("ko-KR", {
    year:"numeric", month:"short", day:"numeric", hour:"numeric", minute:"2-digit"
  });

  function dirty() {
    return !panel.hidden && (title.value.trim() !== base.title ||
      editor.value !== base.content || format.value !== base.format);
  }

  function selection() {
    const from = editor.selectionStart, to = editor.selectionEnd;
    return from === to ? [0, editor.value.length] : [from, to];
  }

  function showRange() {
    const [from, to] = selection();
    const mode = editor.selectionStart === editor.selectionEnd ? "본문 전체" : "선택 영역";
    $("revision-range").textContent = mode + " · " + size(editor.value.slice(from, to)).toLocaleString("ko-KR") + "자";
  }

  function update() {
    const status = $("note-save-state");
    status.dataset.dirty = String(dirty());
    status.textContent = saving ? "저장 중…" : dirty() ? "저장 전" :
      base.id ? "v" + base.revision + " 저장됨" : "새 노트";
    $("note-length").textContent = size(editor.value).toLocaleString("ko-KR") + "자";
    $("save-note").disabled = saving || (!dirty() && !!base.id);
    $("note-history").disabled = !base.id || saving || !!generation;
    $("preview-note").disabled = !!generation;
    $("note-save-copy").disabled = saving;
    $("note-sheet").classList.toggle("code", format.value === "code");
    editor.spellcheck = format.value !== "code";
    title.readOnly = saving;
    editor.readOnly = format.disabled = saving || !!generation;
    $("request-revision").disabled = saving || !!generation;
    instruction.readOnly = !!generation;
    $("revision-pending").hidden = !generation;
    showRange();
  }

  function displayPreview(active) {
    editor.hidden = active;
    preview.hidden = !active;
    $("revision-form").hidden = active;
    $("preview-note").setAttribute("aria-pressed", String(active));
    $("preview-note").querySelector("span").textContent = active ? "편집" : "미리보기";
    $("preview-note").title = active ? "편집" : "미리보기";
    $("preview-note").setAttribute("aria-label", $("preview-note").title);
    $("preview-note").querySelector("use").setAttribute("href", active ? "#pen" : "#eye");
    preview.replaceChildren();
    if (!active) return;
    if (format.value === "code") preview.append(el("pre", "", editor.value));
    else renderMarkdown(preview, editor.value);
    preview.scrollTop = 0;
  }

  $("preview-note").onclick = () => {
    displayPreview(preview.hidden);
    (preview.hidden ? editor : preview).focus();
  };
  title.oninput = editor.oninput = update;
  editor.onselect = editor.onselectionchange = showRange;
  format.onchange = () => { update(); displayPreview(!preview.hidden); };

  async function save(asCopy = false) {
    if (saving || panel.hidden) return false;
    if (size(editor.value) > 64000) {
      errorText("note-error", "본문은 64,000자까지 저장할 수 있어요. 내용을 나눠 주세요.");
      return false;
    }
    const data = {title:title.value.trim() || "제목 없는 노트", content:editor.value, format:format.value};
    const existing = base.id && !asCopy;
    if (existing) data.revision = base.revision;
    saving = true;
    update();
    errorText("note-error");
    try {
      base = await request(existing ? "notes/" + base.id : "notes", existing ? "PUT" : "POST", data);
      title.value = base.title;
      $("note-save-copy").hidden = true;
      return true;
    } catch (error) {
      errorText("note-error", error.message);
      if (existing && [404, 409].includes(error.status)) $("note-save-copy").hidden = false;
      return false;
    } finally {
      saving = false;
      update();
    }
  }
  $("save-note").onclick = () => save();
  $("note-save-copy").onclick = () => save(true);
  $("download-note").onclick = () => downloadText(title.value.trim() || "제목 없는 노트", editor.value, format.value);
  $("copy-note").onclick = async () => {
    try { await navigator.clipboard.writeText(editor.value); toast("노트 본문을 복사했어요."); }
    catch { toast("클립보드 권한을 확인해 주세요."); }
  };

  function ask(dialog) {
    dialog.returnValue = "cancel";
    dialog.showModal();
    return new Promise(resolve => {
      dialog.addEventListener("close", () => resolve(dialog.returnValue), {once:true});
    });
  }

  async function canLeave() {
    if (saving) return false;
    if (generation) cancelRevision();
    if (!dirty()) return true;
    const choice = await ask($("unsaved-note"));
    return choice === "discard" || (choice === "save" && await save());
  }

  function fill(note) {
    title.value = note.title;
    format.value = note.format;
    editor.value = note.content;
    editor.setSelectionRange(0, 0);
    editor.scrollTop = 0;
    instruction.value = "";
    errorText("note-error");
    displayPreview(false);
    update();
    (note.title ? editor : title).focus();
  }

  function show(note) {
    if (panel.hidden) sidebarWasClosed = document.body.classList.contains("closed");
    cancelRevision();
    base = note.id ? {...note, content:note.content.replace(/\r\n?/g, "\n")} : blank;
    panel.hidden = false;
    document.body.classList.add("with-notes");
    $("note-save-copy").hidden = true;
    if (drawer()) sidebar(false);
    fill(note);
    resizeInput();
  }

  function close() {
    cancelRevision();
    panel.hidden = true;
    document.body.classList.remove("with-notes");
    base = blank;
    editor.value = title.value = instruction.value = "";
    preview.replaceChildren();
    sidebar(!mobile.matches && !sidebarWasClosed);
    resizeInput();
    input.focus({preventScroll:true});
  }
  $("close-note").onclick = async () => { if (await canLeave()) close(); };
  window.addEventListener("beforeunload", event => {
    if (dirty() || saving) { event.preventDefault(); event.returnValue = true; }
  });

  function button(content, kind, hint) {
    const code = kind === "code";
    const label = code ? "코드를 작업 노트로 복사" : "답변을 작업 노트로 복사";
    const copy = iconButton("notepad", label, async () => {
      if (!await canLeave()) return;
      const heading = !code && /^#{1,6}\s+(.+)$/m.exec(content)?.[1];
      const name = heading || (code ? (hint || "코드") + " 예제" : hint || "수아의 답변");
      show({content, format:kind, title:Array.from(name.replace(/\s+/g, " ")).slice(0, 80).join("")});
    });
    copy.classList.add("to-note");
    return copy;
  }

  function entry(note, version = false) {
    const control = el("button", version ? "open-version" : "open-note");
    const label = el("span");
    const kind = note.format === "code" ? "코드" : "Markdown";
    label.append(el("strong", "", note.title),
      el("small", "", "v" + note.revision + " · " + kind + " · " + localTime(note.updated_at)));
    control.append(icon(note.format === "code" ? "code" : "document"), label);
    return control;
  }

  let listing, timer;
  async function refreshList() {
    const controller = listing = new AbortController();
    try {
      const items = await request("notes?q=" + encodeURIComponent($("note-search").value.trim()),
        "GET", null, controller.signal);
      if (controller.signal.aborted || !library.open) return;
      const list = $("notes-list");
      list.replaceChildren();
      for (const item of items) {
        const row = el("div", "note-row");
        const open = entry(item);
        open.onclick = async () => {
          open.disabled = true;
          try {
            const note = await request("notes/" + item.id, "GET", null, controller.signal);
            if (!library.open || controller.signal.aborted) return;
            library.close();
            if (base.id === note.id && note.revision === base.revision) {
              editor.focus();
              return;
            }
            if (await canLeave()) show(note);
          } catch (e) {
            if (!controller.signal.aborted) errorText("notes-error", e.message);
          } finally { open.disabled = false; }
        };
        const remove = iconButton("delete", item.title + " 삭제", () => deleteNote(item));
        remove.classList.add("remove");
        row.append(open, remove);
        list.append(row);
      }
      if (!items.length) list.append(el("p", "empty", $("note-search").value.trim() ?
        "검색 결과가 없어요." : "아직 저장한 노트가 없어요."));
    } catch (e) {
      if (!controller.signal.aborted) errorText("notes-error", e.message);
    }
  }

  async function deleteNote(item) {
    if (base.id === item.id && dirty()) {
      errorText("notes-error", "편집 중인 노트를 저장하거나 닫은 뒤 삭제해 주세요.");
      return;
    }
    $("delete-note-text").textContent = "‘" + item.title + "’의 모든 버전을 삭제합니다. 이 작업은 되돌릴 수 없어요.";
    if (await ask($("delete-note")) !== "delete") return;
    try {
      await request("notes/" + item.id + "?revision=" + item.revision, "DELETE");
      if (base.id === item.id && !dirty()) close();
      if (library.open) await refreshList();
    } catch (e) { errorText("notes-error", e.message); }
  }

  $("browse-notes").onclick = $("open-notes").onclick = () => {
    if (saving) return;
    if (generation) return toast("수정 제안을 기다리거나 중지해 주세요.");
    $("note-search").value = "";
    $("notes-list").replaceChildren();
    errorText("notes-error");
    library.showModal();
    $("note-search").focus();
    refreshList();
  };
  library.onclose = () => {
    listing?.abort();
    clearTimeout(timer);
    $("notes-list").replaceChildren();
  };
  $("note-search").oninput = () => {
    listing?.abort();
    clearTimeout(timer);
    errorText("notes-error");
    timer = setTimeout(refreshList, 130);
  };
  $("new-note").onclick = async () => {
    library.close();
    if (await canLeave()) show(blank);
  };

  const versions = $("note-versions"), restore = $("restore-version");
  let viewing;
  $("note-history").onclick = async () => {
    const path = "notes/" + base.id + "/versions";
    const list = $("versions-list");
    list.replaceChildren();
    $("version-text").textContent = "";
    restore.disabled = true;
    errorText("versions-error");
    versions.showModal();
    const controller = viewing = new AbortController();
    try {
      const items = await request(path, "GET", null, controller.signal);
      if (controller.signal.aborted) return;
      for (const item of items) {
        const select = entry(item, true);
        select.onclick = async () => {
          viewing.abort();
          const selected = viewing = new AbortController();
          for (const row of list.children) row.setAttribute("aria-pressed", String(row === select));
          restore.disabled = true;
          $("version-text").textContent = "";
          errorText("versions-error");
          try {
            const note = await request(path + "/" + item.revision, "GET", null, selected.signal);
            if (selected.signal.aborted) return;
            $("version-text").textContent = note.content || "본문이 비어 있어요.";
            $("version-text").classList.toggle("code", note.format === "code");
            restore.disabled = false;
            restore.onclick = async () => {
              versions.close();
              // Preserve the latest revision as the optimistic write condition.
              // Restoring only edits the local draft until the user saves it.
              if (await canLeave()) fill(note);
            };
          } catch (e) {
            if (!selected.signal.aborted) errorText("versions-error", e.message);
          }
        };
        list.append(select);
      }
      list.firstElementChild?.click();
    } catch (e) {
      if (!controller.signal.aborted) errorText("versions-error", e.message);
    }
  };
  versions.onclose = () => {
    viewing?.abort();
    $("version-text").textContent = "";
    $("versions-list").replaceChildren();
    restore.onclick = null;
  };

  function cancelRevision() {
    generation?.abort();
    generation = null;
    update();
  }
  $("cancel-revision").onclick = cancelRevision;
  $("revision-form").onsubmit = async event => {
    event.preventDefault();
    if (generation || saving || editor.hidden) return;
    const [from, to] = selection();
    const original = editor.value.slice(from, to);
    if (!original.trim()) return errorText("note-error", "수정할 내용을 입력하거나 선택해 주세요.");
    if (!instruction.value.trim()) return errorText("note-error", "수정 요청을 입력해 주세요.");
    if (size(original) > 4000) return errorText("note-error", "수정할 부분을 4,000자 이내로 선택해 주세요.");
    if (state.request) return errorText("note-error", "대화 응답이 끝나면 다시 요청해 주세요.");
    errorText("note-error");
    const data = {text:original, instruction:instruction.value.trim(), format:format.value};
    const controller = generation = new AbortController();
    update();
    try {
      const result = await request("revise", "POST", data, controller.signal);
      if (controller.signal.aborted) return;
      $("revision-original").textContent = original;
      $("revision-result").textContent = result.text;
      $("revision-comparison").classList.toggle("code", data.format === "code");
      $("apply-revision").onclick = () => {
        review.close();
        editor.setRangeText(result.text, from, to, "select");
        instruction.value = "";
        editor.focus();
        update();
      };
      review.showModal();
    } catch (e) {
      if (!controller.signal.aborted) errorText("note-error", e.message);
    } finally {
      if (generation === controller) {
        generation = null;
        update();
      }
    }
  };
  review.onclose = () => {
    $("apply-revision").onclick = null;
    $("revision-original").textContent = $("revision-result").textContent = "";
  };
  document.addEventListener("keydown", event => {
    if (panel.hidden || event.isComposing || document.querySelector("dialog[open]")) return;
    const ctrl = event.ctrlKey || event.metaKey;
    if (ctrl && event.code === "KeyS") {
      event.preventDefault();
      if (!$("save-note").disabled) save();
    } else if (standalone.matches && ctrl &&
        (event.code === "KeyK" || (event.shiftKey && event.code === "KeyF"))) {
      event.preventDefault();
      toast("노트를 닫으면 대화로 돌아갑니다.");
    } else if (event.key === "Escape" && panel.contains(event.target)) {
      event.preventDefault();
      if (generation) cancelRevision();
      else if (!preview.hidden) $("preview-note").click();
      else $("close-note").click();
    }
  }, true);
  standalone.onchange = () => {
    if (standalone.matches && !panel.hidden) sidebar(false);
    resizeInput();
  };
  return {button};
})();
