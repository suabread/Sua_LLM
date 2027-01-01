"use strict";

const {renderLibrary, openLibrary} = (() => {
  const form = $("add-item"), title = $("doc-name"), choose = $("choose-file");
  const filter = $("document-filter"), preview = $("import-preview"), save = $("save");
  let visit = 0, loading, replacement, saving;
  const current = id => library.open && id === visit;
  const normalize = value => value.normalize("NFC").toLowerCase();

  function renderLibrary() {
    const docs = activeKind === "documents";
    const list = $("items"), query = normalize(filter.value.trim());
    const words = query.split(/\s+/);
    list.replaceChildren();
    for (const item of state[activeKind]) {
      if (query) {
        const value = normalize(docs ? item.name : item.content);
        if (docs ? !value.includes(query) : !words.every(word => value.includes(word))) continue;
      }
      const row = el("div", "item");
      if (docs) {
        const open = el("button", "open-document");
        const label = el("span", "", item.name);
        label.append(el("small", "", "검색 단락 " + item.chunks + "개"));
        open.append(icon("document"), label);
        open.title = item.name + " 열기";
        open.onclick = () => evidence.open(item.id);
        row.append(open);
      } else {
        const edit = iconButton("pen", "기억 수정", () => editMemory(item));
        edit.classList.add("edit-memory");
        row.append(icon("memory"), el("span", "", item.content), edit);
      }
      row.append(removeButton(activeKind, item));
      list.append(row);
    }
    const count = state[activeKind].length;
    $("library-search").hidden = !docs && !count;
    $("library-count").textContent = query ? list.childElementCount + "개 일치" : count + " / 128개";
    if (!list.childElementCount) {
      const empty = docs ? "보관함이 비어 있어요." : "저장된 기억이 없어요.";
      const missing = docs ? "일치하는 문서가 없어요." : "일치하는 기억이 없어요.";
      list.append(el("p", "empty", query && count ? missing : empty));
    }
  }

  function controls() {
    const locked = Boolean(loading || replacement || saving);
    choose.disabled = save.disabled = title.readOnly = field.readOnly = locked;
    save.textContent = saving ? "저장 중…" : "저장";
    $("import-progress").hidden = !loading;
    $("replace-file").hidden = !replacement;
  }

  function reset() {
    visit++;
    loading?.abort();
    loading = replacement = saving = null;
    library.classList.remove("dragging");
    filter.value = preview.textContent = "";
    preview.hidden = true;
    form.reset();
    libraryError();
    controls();
  }

  function openLibrary(kind) {
    reset();
    activeKind = kind;
    const docs = kind === "documents", id = visit;
    library.classList.toggle("is-documents", docs);
    $("library-title").textContent = docs ? "문서 보관함" : "내 기억";
    $("library-description").textContent = docs
      ? "이 PC에서 텍스트만 추출합니다. 내용을 확인하고 저장하면 수아가 문서를 검색할 수 있어요."
      : "이 PC에 최대 128개까지 저장해요. 기억 활용을 켜면 질문에 맞는 기억과 답변 선호를 최대 12개까지 참고해요.";
    if (state.projectId) {
      $("library-description").textContent = docs
        ? "일반 대화와 공유하는 보관함입니다. 새 문서는 저장한 뒤 프로젝트 설정에서 선택하세요. 삭제하면 모든 프로젝트에서 사라집니다."
        : "일반 대화에서 사용할 개인 기억을 관리합니다. 프로젝트 대화는 개인 기억을 읽거나 새로 저장하지 않아요.";
    }
    $("file-options").hidden = !docs;
    $("memory-label").hidden = docs;
    $("library-entries-title").textContent = docs ? "저장한 문서" : "저장한 기억";
    filter.placeholder = docs ? "제목으로 찾기" : "기억에서 단어로 찾기";
    filter.setAttribute("aria-label", docs ? "문서 제목 검색" : "기억 내용 검색");
    filter.maxLength = docs ? 255 : 300;
    title.required = docs;
    field.maxLength = docs ? 200000 : 300;
    field.placeholder = docs ? "문서 내용을 붙여 넣거나 불러온 본문을 확인하세요." : "예시) 요약은 세 문장으로 작성해 줘.";
    field.setAttribute("aria-label", docs ? "문서 내용" : "기억할 내용");
    updateLimit();
    renderLibrary();
    library.showModal();
    library.scrollTop = 0;
    (docs ? choose : field).focus({preventScroll:true});
    refresh(kind).catch(error => { if (current(id)) libraryError(error.message); });
  }
  library.addEventListener("close", () => { if (!library.open) reset(); });
  $("open-memories").onclick = () => openLibrary("memories");
  $("open-documents").onclick = () => openLibrary("documents");
  $("attach").onclick = () => { openLibrary("documents"); file.click(); };
  filter.oninput = renderLibrary;
  filter.onkeydown = event => {
    if (event.isComposing) return;
    if (event.key === "Escape" && filter.value) {
      event.preventDefault();
      filter.value = "";
      renderLibrary();
    } else if (event.key === "Enter") {
      event.preventDefault();
      $("items").querySelector(".open-document, .edit-memory")?.click();
    }
  };
  form.onkeydown = event => {
    if ((event.ctrlKey || event.metaKey) && event.key === "Enter" && !event.isComposing && !save.disabled) {
      event.preventDefault();
      form.requestSubmit();
    }
  };

  function readBase64(selected, signal) {
    return new Promise((resolve, reject) => {
      const reader = new FileReader();
      reader.onload = () => resolve(reader.result.slice(reader.result.lastIndexOf(",") + 1));
      reader.onerror = () => reject(new Error("파일을 읽지 못했어요. 파일 상태를 확인해 주세요."));
      reader.onabort = () => reject(signal.reason);
      signal.addEventListener("abort", () => reader.abort(), {once:true});
      reader.readAsDataURL(selected);
    });
  }

  async function load(selected) {
    replacement = null;
    loading = new AbortController();
    const {signal} = loading;
    controls();
    libraryError();
    $("import-stage").textContent = "파일 읽는 중…";
    try {
      let text, summary;
      if (/\.(pdf|docx)$/i.test(selected.name)) {
        const data = await readBase64(selected, signal);
        if (signal.aborted || !library.open) return;
        $("import-stage").textContent = "이 PC에서 본문 추출 중…";
        const result = await request("documents/extract", "POST", {name:selected.name, data}, signal);
        text = result.content;
        summary = result.format === "pdf" ? "PDF " + result.pages + "쪽" : "DOCX";
        if (result.skipped_pages) summary += " 중 텍스트 없는 " + result.skipped_pages + "쪽 제외";
      } else {
        const bytes = await selected.arrayBuffer();
        text = new TextDecoder("utf-8", {fatal:true}).decode(bytes);
        summary = "UTF-8";
      }
      if (signal.aborted || !library.open) return;
      text = text.replace(/\r\n?/g, "\n");
      if (text.length > field.maxLength) return libraryError("문서 내용을 20만 자 이하로 줄여 주세요.");
      if (!text.trim() || text.includes("\0")) return libraryError("읽을 수 있는 텍스트가 없어요.");
      title.value = selected.name;
      field.value = text;
      field.setSelectionRange(0, 0);
      field.scrollTop = 0;
      preview.textContent = summary + " · 본문을 확인하고 필요한 부분을 수정한 뒤 저장하세요.";
      preview.hidden = false;
      updateLimit();
    } catch (error) {
      if (!signal.aborted && library.open) libraryError(error instanceof TypeError
        ? "UTF-8로 저장한 텍스트 파일인지 확인해 주세요." : error.message);
    } finally {
      if (signal === loading?.signal) {
        loading = null;
        controls();
        if (library.open) (signal.aborted || !$("library-error").hidden ? choose : field).focus({preventScroll:true});
      }
    }
  }

  function select(files) {
    if (!files?.length || !library.open || activeKind !== "documents" || choose.disabled) return;
    if (files.length !== 1) return libraryError("파일을 한 번에 하나씩 여세요.");
    const selected = files[0];
    if (!/\.(txt|md|pdf|docx)$/i.test(selected.name)) return libraryError("TXT, MD, PDF 또는 DOCX 파일을 선택해 주세요.");
    if (selected.name.length > title.maxLength) return libraryError("파일 이름을 255자 이하로 줄여 주세요.");
    if (/\.(pdf|docx)$/i.test(selected.name)) {
      if (selected.size > 8 * 1024 * 1024) return libraryError("8MB 이하의 PDF 또는 DOCX 파일을 선택해 주세요.");
    } else if (selected.size > 800003) return libraryError("20만 자 이하의 파일만 저장할 수 있어요.");
    if (!title.value && !field.value) return load(selected);
    libraryError();
    replacement = selected;
    controls();
    $("keep-draft").focus();
  }

  choose.onclick = () => file.click();
  file.onchange = () => { select(file.files); file.value = ""; };
  $("replace-draft").onclick = () => load(replacement);
  $("keep-draft").onclick = () => { replacement = null; controls(); choose.focus(); };
  $("cancel-import").onclick = () => loading?.abort();
  library.ondragover = event => {
    if (!event.dataTransfer.types.includes("Files")) return;
    event.preventDefault();
    const allowed = activeKind === "documents" && !choose.disabled;
    event.dataTransfer.dropEffect = allowed ? "copy" : "none";
    library.classList.toggle("dragging", allowed);
  };
  library.ondragleave = event => {
    if (!library.contains(event.relatedTarget)) library.classList.remove("dragging");
  };
  library.ondrop = event => {
    if (!event.dataTransfer.types.includes("Files")) return;
    event.preventDefault();
    library.classList.remove("dragging");
    select(event.dataTransfer.files);
  };

  form.onsubmit = async event => {
    event.preventDefault();
    if (save.disabled) return;
    const kind = activeKind, id = visit;
    const data = {content:field.value.trim()};
    if (kind === "documents") data.name = title.value.trim();
    if (!data.content || data.name === "") return libraryError("빈칸을 채워 주세요.");
    saving = true;
    controls();
    libraryError();
    try {
      await request(kind, "POST", data);
      if (current(id)) {
        form.reset();
        preview.hidden = true;
        filter.value = "";
        updateLimit();
      }
      await refresh(kind);
    } catch (error) { (current(id) ? libraryError : notice)(error.message); }
    finally {
      if (current(id)) {
        saving = false;
        controls();
      }
    }
  };
  return {renderLibrary, openLibrary};
})();
