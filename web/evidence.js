"use strict";

const evidence = (() => {
  const picker = $("evidence"), button = $("use-docs"), badge = $("focus-docs");
  const search = $("scope-search"), query = $("preview-query"), run = $("preview-run");
  const reader = $("doc-reader"), body = $("reader-text"), find = $("reader-find");
  let scope = "auto", current = [], choice, chosen, docs = [], visit = 0, preview;
  let reading, article = "", highlights = [], selected = 0;

  // Chrome otherwise consumes the first Escape to clear a populated search input.
  for (const field of [find, search]) field.addEventListener("keydown", event => {
    if (event.key !== "Escape" || event.isComposing) return;
    event.preventDefault();
    field.closest("dialog").close();
  });

  // Mark one match at a time. A single-letter search can have 200,000 results.
  function locate(step = 0) {
    const term = find.value;
    if (!step) {
      selected = 0;
      highlights = [];
      if (term) {
        const pattern = new RegExp(term.replace(/[.*+?^$()|[\]{}\\]/g, "\\$&"), "gi");
        for (const match of article.matchAll(pattern)) highlights.push(match.index);
      }
    }
    const n = highlights.length;
    $("reader-prev").disabled = $("reader-next").disabled = n < 2;
    if (!n) {
      $("reader-count").textContent = term ? "0건" : "";
      body.textContent = article;
      body.scrollTop = 0;
      return;
    }
    selected = (selected + step + n) % n;
    $("reader-count").textContent = (selected + 1) + "/" + n;
    const at = highlights[selected], end = at + term.length;
    const match = el("mark", "", article.slice(at, end));
    body.replaceChildren(article.slice(0, at), match, article.slice(end));
    match.scrollIntoView({block:"center"});
  }
  find.oninput = () => locate();
  find.onkeydown = event => {
    if (event.key === "Enter" && !event.isComposing) {
      event.preventDefault();
      locate(event.shiftKey ? -1 : 1);
    }
  };
  $("reader-prev").onclick = () => locate(-1);
  $("reader-next").onclick = () => locate(1);
  reader.onclose = () => {
    if (reader.open) return;
    reading?.abort();
    article = find.value = "";
    highlights = [];
    body.replaceChildren();
  };

  async function open(id, excerpt = "") {
    if (reader.open) return;
    reading?.abort();
    const controller = reading = new AbortController();
    article = find.value = "";
    locate();
    find.disabled = true;
    $("reader-name").textContent = "문서 보기";
    const info = $("reader-meta");
    info.textContent = "불러오는 중…";
    reader.showModal();
    try {
      const doc = await request("documents/" + id, "GET", null, controller.signal);
      if (reading !== controller || controller.signal.aborted || !reader.open) return;
      article = doc.content;
      $("reader-name").textContent = doc.name;
      info.textContent = doc.legacy ? "이전 버전의 검색 단락입니다. 경계의 문구가 겹칠 수 있어요."
        : "저장한 텍스트 · " + article.length.toLocaleString("ko-KR") + "자";
      find.disabled = false;
      // A search input strips newlines. Focus the entire excerpt independently.
      const at = excerpt ? article.indexOf(excerpt) : -1;
      if (at === -1) {
        body.textContent = article;
        body.scrollTop = 0;
      } else {
        const mark = el("mark", "cited-text", excerpt);
        body.replaceChildren(article.slice(0, at), mark, article.slice(at + excerpt.length));
        info.textContent += " · 참고한 단락을 표시했어요.";
        mark.scrollIntoView({block:"center"});
      }
    } catch (error) {
      if (reading === controller && !controller.signal.aborted) info.textContent = error.message;
    }
  }

  function reference(source, number) {
    const item = el("div", "source");
    item.dataset.docId = source.id;
    const link = el("button", "source-title");
    link.append(el("strong", "", "[" + number + "] " + source.name), icon("eye"));
    link.title = "문서에서 확인";
    link.onclick = () => open(source.id, source.excerpt);
    item.append(link, el("div", "source-body", source.excerpt));
    return item;
  }

  function references(reply, answer, sources) {
    const lookup = new Map(), details = el("details");
    details.append(el("summary", "", "참고 자료 " + sources.length + "개"));
    for (const [i, item] of sources.entries()) {
      const number = item.ordinal ?? i + 1;
      lookup.set(number, item);
      details.append(reference(item, number));
    }
    // Only connect actual source IDs present on this turn. Never change code,
    // stored Markdown, copied text, or the ordinal of a deleted reference.
    const walker = document.createTreeWalker(answer, NodeFilter.SHOW_TEXT);
    const nodes = [];
    while (walker.nextNode()) {
      const node = walker.currentNode;
      if (node.data.includes("[") && !node.parentElement.closest("pre,code,button,.md-math,.snippet")) nodes.push(node);
    }
    for (const node of nodes) {
      const frag = document.createDocumentFragment();
      let from = 0;
      for (const match of node.data.matchAll(/\[([1-9]\d?)\](?!\()/g)) {
        const source = lookup.get(Number(match[1]));
        if (!source) continue;
        const link = el("button", "citation", match[0]);
        link.dataset.docId = source.id;
        link.title = source.name;
        link.setAttribute("aria-label", "참고 자료 " + match[1] + " · " + source.name);
        link.onclick = () => open(source.id, source.excerpt);
        frag.append(node.data.slice(from, match.index), link);
        from = match.index + match[0].length;
      }
      if (from) {
        frag.append(node.data.slice(from));
        node.replaceWith(frag);
      }
    }
    reply.append(details);
  }

  function draw() {
    button.setAttribute("aria-pressed", String(scope !== "off"));
    button.querySelector("span").textContent = scope === "off" ? "참조 끔" : "문서 참조";
    badge.hidden = scope !== "pick";
    badge.querySelector("strong").textContent = current.length === 1 ? current[0].name : "선택 문서 " + current.length + "개";
    badge.title = current.map(item => item.name).join("\n");
  }
  function reset() {
    if (scope === "pick") {
      scope = "auto";
      current = [];
      draw();
    }
  }
  function payload(remote) {
    if (remote || scope === "off") return {use_docs:false};
    return scope === "pick" ? {use_docs:true, document_ids:current.map(item => item.id)} : {use_docs:true};
  }
  function removed(id) {
    for (const link of document.querySelectorAll("#messages .citation")) {
      if (link.dataset.docId === id) link.replaceWith(link.textContent);
    }
    // Never expand a missing selection to the entire library without consent.
    if (current.some(doc => doc.id === id)) badge.querySelector("strong").textContent = "문서를 다시 선택하세요";
  }
  function clearResults() {
    preview?.abort();
    preview = null;
    $("preview-status").textContent = "";
    $("preview-passages").replaceChildren();
  }
  function validate() {
    const invalid = choice === "pick" && (!chosen.size || chosen.size > 6);
    $("scope-apply").disabled = invalid;
    $("scope-clear").disabled = !chosen.size;
    $("scope-summary").textContent = choice === "pick" ? chosen.size + " / 6개 선택" :
      choice === "off" ? "보관함 검색 안 함" : "검색 범위 " + docs.length + "개";
    run.disabled = invalid || !query.value.trim() || !docs.length || Boolean(preview);
  }
  function list() {
    const container = $("scope-docs"), term = search.value.trim().toLocaleLowerCase();
    container.replaceChildren();
    for (const doc of docs.filter(d => d.name.toLocaleLowerCase().includes(term))) {
      const row = el("div", "scope-row"), label = el("label");
      const box = el("input");
      box.type = "checkbox";
      box.checked = chosen.has(doc.id);
      box.disabled = !box.checked && chosen.size >= 6;
      box.onchange = () => {
        if (box.checked) chosen.add(doc.id);
        else chosen.delete(doc.id);
        for (const other of container.querySelectorAll("input")) other.disabled = !other.checked && chosen.size >= 6;
        clearResults();
        validate();
      };
      const title = el("span", "", doc.name);
      title.title = doc.name;
      const pos = docs.findIndex(item => item.id === doc.id);
      if (docs.some(other => other.id !== doc.id && other.name === doc.name)) title.append(" · 문서 " + (pos + 1));
      label.append(box, title);
      row.append(label, iconButton("eye", doc.name + " 보기", () => open(doc.id)));
      container.append(row);
    }
    if (!container.childElementCount) container.append(el("p", "", term ? "일치하는 문서가 없어요."
      : state.projectId ? "프로젝트 설정에서 문서를 먼저 연결하세요." : "문서 보관함에 자료를 먼저 추가하세요."));
  }
  function mode(value) {
    choice = value;
    for (const option of $("scope-options").children) option.setAttribute("aria-pressed", String(option.dataset.scope === value));
    $("scope-selection").hidden = value !== "pick";
    $("scope-preview").hidden = value === "off";
    $("scope-description").textContent = value === "pick"
      ? "현재 대화에서 선택한 문서의 발췌문만 근거로 요청합니다. 이전 문답과 개인 기억은 제외해요. 대화를 바꾸거나 새로고침하면 선택이 풀려요."
      : value === "off" ? "보관함을 검색하지 않아요. 이전 문답에 포함된 내용은 남아 있어요."
      : projects.searchHint() + " 질문을 보내기 전에 검색 결과를 확인할 수 있어요.";
    clearResults();
    list();
    validate();
  }
  async function show() {
    if (busy() || picker.open) return;
    const ticket = ++visit;
    search.value = "";
    query.value = input.value.trim().replace(/\r?\n/g, " ");
    docs = [];
    chosen = new Set();
    errorText("scope-error");
    mode(scope);
    picker.showModal();
    picker.scrollTop = 0;
    try {
      const [records, project] = await Promise.all([
        request("documents"), state.projectId ? request("projects/" + state.projectId) : null
      ]);
      if (ticket !== visit || !picker.open) return;
      docs = project ? records.filter(doc => project.document_ids.includes(doc.id)) : records;
      chosen = new Set(current.map(doc => doc.id).filter(id => docs.some(doc => doc.id === id)));
      if (chosen.size < current.length) errorText("scope-error", "사용할 수 없는 문서가 있어요. 선택을 확인하세요.");
      list();
      validate();
    } catch (error) {
      if (ticket === visit) errorText("scope-error", error.message);
    }
  }
  async function inspect() {
    if (run.disabled) return;
    const controller = preview = new AbortController();
    const status = $("preview-status"), items = $("preview-passages");
    status.textContent = "검색 중…";
    items.replaceChildren();
    validate();
    try {
      const data = {chat_id:state.current, project_id:state.projectId, message:query.value.trim()};
      if (choice === "pick") data.document_ids = [...chosen];
      const passages = await request("documents/preview", "POST", data, controller.signal);
      if (controller !== preview) return;
      status.textContent = passages.length ? "후보 단락 " + passages.length + "개 · 질문과 문맥 한도에 따라 달라질 수 있어요."
        : "관련 단락이 없어요. 다른 표현을 사용해 보세요.";
      for (const part of passages) items.append(reference(part, part.ordinal));
      if (passages.length) items.scrollIntoView({block:"nearest"});
    } catch (error) {
      if (controller === preview) status.textContent = error.message;
    } finally {
      if (controller === preview) {
        preview = null;
        validate();
      }
    }
  }
  picker.onclose = () => { if (!picker.open) { visit++; clearResults(); } };
  button.onclick = badge.onclick = show;
  for (const option of $("scope-options").children) option.onclick = () => mode(option.dataset.scope);
  $("scope-clear").onclick = () => { chosen.clear(); clearResults(); list(); validate(); };
  search.oninput = list;
  query.oninput = () => { clearResults(); validate(); };
  query.onkeydown = event => { if (event.key === "Enter" && !event.isComposing) inspect(); };
  run.onclick = inspect;
  $("scope-apply").onclick = () => {
    scope = choice;
    current = choice === "pick" ? [...chosen].map(id => docs.find(doc => doc.id === id)) : [];
    draw();
    picker.close();
    input.focus();
  };
  return {open, references, payload, reset, removed};
})();
