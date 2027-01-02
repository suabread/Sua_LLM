"use strict";

const projects = (() => {
  const picker = $("project-picker"), editor = $("project-editor"), mover = $("move-project");
  const greeting = $("greeting").querySelector("h2"), welcome = greeting.textContent;
  const indicator = $("project-indicator"), scope = $("edit-current-project");
  let items = [], latest, editing, selected;
  let visit = 0;
  const find = id => items.find(item => item.id === id);

  function searchHint() {
    if (!state.projectId) return "보관함에서 관련 문서를 찾아요.";
    return find(state.projectId)?.document_ids.length
      ? "프로젝트에서 선택한 문서만 검색해요." : "프로젝트 설정에서 참고 문서를 선택해 주세요.";
  }

  function activate(id) {
    state.projectId = id;
    document.body.classList.toggle("in-project", Boolean(id));
    indicator.hidden = $("project-scope").hidden = $("project-summary").hidden = !id;
    const item = find(id);
    const name = item?.name || "삭제된 프로젝트";
    for (const button of [indicator, scope]) {
      button.querySelector("span").textContent = name;
      button.title = name + " · " + button.getAttribute("aria-label");
    }
    const letters = Array.from(name);
    greeting.textContent = id ? (letters.length > 22 ? letters.slice(0, 21).join("") + "…" : name) : welcome;
    $("project-summary").textContent = item
      ? "참고 문서 " + item.document_ids.length + "개 · 개인 기억 꺼짐"
      : "프로젝트 목록에서 다른 대화를 선택해 주세요.";
    $("use-docs").title = searchHint();
    $("project-count").textContent = items.length;
  }

  async function reload() {
    const pending = latest = request("projects");
    const data = await pending;
    if (latest !== pending) return;
    items = data;
    activate(state.projectId);
  }

  function choice(item, active, action) {
    const button = el("button", "choose-project");
    const text = el("span");
    const count = state.chats.filter(chat => (chat.project_id ?? null) === item.id).length;
    const summary = item.id ? "참고 문서 " + item.document_ids.length + "개" : "전체 문서 보관함";
    text.append(el("strong", "", item.name), el("small", "", "대화 " + count + "개 · " + summary));
    button.append(icon(item.id ? "project" : "chat"), text);
    button.setAttribute("aria-pressed", String(item.id === active));
    button.title = item.name;
    button.onclick = action;
    return button;
  }

  function select(id) {
    picker.close();
    if (id !== state.projectId) startChat(id);
    else if (drawer()) sidebar(false);
  }

  $("all-chats").onclick = $("leave-project").onclick = () => select(null);
  $("open-projects").onclick = indicator.onclick = async () => {
    if (busy()) return;
    const current = ++visit;
    errorText("picker-error");
    const list = $("project-list");
    list.replaceChildren(el("p", "empty", "불러오는 중…"));
    $("all-chats").setAttribute("aria-pressed", String(!state.projectId));
    picker.showModal();
    try {
      await Promise.all([reload(), refresh("chats")]);
      if (current !== visit || !picker.open) return;
      list.replaceChildren();
      for (const item of items) {
        const row = el("div", "project-row");
        const edit = iconButton("pen", item.name + " 설정", () => openEditor(item.id));
        edit.classList.add("edit-project");
        row.append(choice(item, state.projectId, () => select(item.id)), edit);
        list.append(row);
      }
      if (!items.length) list.append(el("p", "empty", "새 프로젝트를 만들어 대화를 모아 보세요."));
    } catch (error) {
      if (current !== visit || !picker.open) return;
      list.replaceChildren();
      errorText("picker-error", error.message);
    }
  };

  function countChosen() {
    $("chosen-count").textContent = selected.size + "개 선택";
  }

  function documents() {
    const list = $("project-documents");
    const term = $("project-doc-search").value.trim().toLowerCase();
    list.replaceChildren();
    for (const [index, doc] of state.documents.entries()) {
      if (!doc.name.toLowerCase().includes(term)) continue;
      const label = el("label"), check = el("input");
      check.type = "checkbox";
      check.checked = selected.has(doc.id);
      check.onchange = () => {
        if (check.checked) selected.add(doc.id);
        else selected.delete(doc.id);
        countChosen();
      };
      const sameName = state.documents.some(other => other.id !== doc.id && other.name === doc.name);
      const suffix = sameName ? " · 보관함 " + (index + 1) + "번째 · " + doc.chunks + "단락" : "";
      label.append(check, el("span", "", doc.name + suffix));
      list.append(label);
    }
    if (!list.childElementCount) list.append(el("p", "empty", term
      ? "일치하는 문서가 없어요." : "문서 보관함에 자료를 추가한 뒤 선택하세요."));
    countChosen();
  }

  async function openEditor(id) {
    if (busy()) return;
    const current = ++visit;
    const fromPicker = picker.open;
    try {
      await Promise.all([reload(), refresh("documents")]);
      if (current !== visit || (fromPicker ? !picker.open : state.projectId !== id) || busy()) return;
      editing = find(id);
      if (id && !editing) throw new Error("삭제된 프로젝트예요. 프로젝트 목록을 다시 열어 주세요.");
      selected = new Set(editing?.document_ids);
      $("project-form-title").textContent = editing ? "프로젝트 설정" : "새 프로젝트";
      $("project-name").value = editing?.name || "";
      $("project-instructions").value = editing?.instructions || "";
      $("project-doc-search").value = "";
      $("delete-project").hidden = !editing;
      errorText("project-error");
      documents();
      picker.close();
      editor.showModal();
      editor.scrollTop = 0;
      $("project-name").focus();
    } catch (error) {
      if (current !== visit) return;
      if (picker.open) errorText("picker-error", error.message);
      else notice(error.message);
    }
  }
  $("project-doc-search").oninput = documents;
  $("new-project").onclick = () => openEditor(null);
  scope.onclick = () => openEditor(state.projectId);

  async function save(remove = false) {
    const name = $("project-name").value.trim();
    if (!remove && !name) return errorText("project-error", "프로젝트 이름을 입력해 주세요.");
    const data = {name, instructions:$("project-instructions").value.trim(), document_ids:[...selected]};
    editor.inert = true;
    editor.oncancel = event => event.preventDefault();
    try {
      if (remove) {
        await request("projects/" + editing.id + "?updated_at=" + encodeURIComponent(editing.updated_at), "DELETE");
        items = items.filter(item => item.id !== editing.id);
        editor.close();
        if (state.projectId === editing.id) startChat(null);
        drafts.delete("new:" + editing.id);
        activate(state.projectId);
        await refresh("chats");
        toast("프로젝트를 삭제했어요. 대화와 문서는 남아 있어요.");
      } else {
        const saved = editing
          ? await request("projects/" + editing.id, "PUT", {...data, updated_at:editing.updated_at})
          : await request("projects", "POST", data);
        items = [saved, ...items.filter(item => item.id !== saved.id)];
        editor.close();
        if (!editing) startChat(saved.id);
        else activate(state.projectId);
        toast(editing ? "다음 질문부터 변경한 설정을 사용해요." : "프로젝트를 만들었어요.");
      }
    } catch (error) {
      if (editor.open) {
        errorText("project-error", error.message);
        $("project-error").scrollIntoView({block:"center"});
      } else notice(error.message);
    } finally {
      editor.inert = false;
      editor.oncancel = null;
    }
  }
  $("project-form").onsubmit = event => {
    event.preventDefault();
    save();
  };
  $("delete-project").onclick = () => {
    const dialog = $("remove-project");
    $("remove-description").textContent = "‘" + editing.name +
      "’의 지침, 저장한 작업 양식과 문서 연결을 삭제합니다. 대화는 일반 대화로 돌아가고 원본 문서는 보관함에 남아요.";
    dialog.returnValue = "";
    dialog.onclose = () => { if (dialog.returnValue === "delete") save(true); };
    dialog.showModal();
  };

  async function move(chat) {
    const current = ++visit;
    const list = $("destinations");
    list.replaceChildren();
    errorText("move-error");
    mover.showModal();
    try {
      await reload();
      if (current !== visit || !mover.open) return;
      const active = chat.project_id ?? null;
      for (const item of [{id:null, name:"일반 대화"}, ...items]) {
        const button = choice(item, active, async () => {
          mover.inert = true;
          mover.oncancel = event => event.preventDefault();
          try {
            await request("chats/" + chat.id + "/project", "PUT",
              {project_id:item.id, expected_project_id:active});
            mover.close();
            if (state.current === chat.id) {
              $("messages").querySelector(".memory-card")?.remove();
              activate(item.id);
              resetHistory();
              if (drawer()) sidebar(false);
            }
            await refresh("chats");
            toast("‘" + item.name + "’에 대화를 옮겼어요.");
          } catch (error) {
            if (mover.open) errorText("move-error", error.message);
            else notice(error.message);
          } finally {
            mover.inert = false;
            mover.oncancel = null;
          }
        });
        button.disabled = active === item.id;
        list.append(button);
      }
      if (!items.length) list.append(el("p", "empty", "사이드바에서 먼저 프로젝트를 만들어 주세요."));
    } catch (error) {
      if (current === visit && mover.open) errorText("move-error", error.message);
    }
  }
  reload().catch(error => notice(error.message));
  return {activate, reload, move, searchHint};
})();
