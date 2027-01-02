"use strict";

const models = (() => {
  const picker = $("model-picker"), settings = $("model-settings"), review = $("cloud-review");
  const name = $("provider-model"), key = $("provider-key"), submit = $("apply-provider");
  const sessions = new Map(), names = new Map();
  const labels = {openai:"GPT", gemini:"Gemini", anthropic:"Claude"};
  let catalog, selected = null, mode = "fast", editing;
  const modelId = p => names.get(p.id) || p.model;
  const connected = p => sessions.has(p.id) || p.configured;
  const tag = () => selected ? selected.id + ":" + modelId(selected) : "local:" + mode;
  const label = value => {
    if (!value) return "";
    const [provider, model] = value.split(":");
    if (provider === "local") return "수아 · " + ({deep:"심층 사고", auto:"자동 선택", fast:"빠른 답변",
      calc:"로컬 계산기", review:"검토 답변"}[model] || model);
    return (labels[provider] || "외부 API") + " · " + model;
  };
  function draw() {
    const remote = Boolean(selected);
    const button = $("choose-model"), depth = $("quick-depth");
    button.querySelector("span").textContent = remote ? selected.label : "수아";
    button.querySelector("use").setAttribute("href", remote ? "#cloud" : "#chip");
    button.title = remote ? modelId(selected) : catalog?.local || "로컬 모델";
    button.setAttribute("aria-label", "답변 모델 선택 · " + label(tag()));
    depth.hidden = remote || !catalog?.deep;
    depth.replaceChildren(icon("spark"), ({auto:"자동 선택", review:"검토 답변"})[mode] || "심층 사고");
    depth.setAttribute("aria-pressed", String(mode !== "fast"));
    depth.title = mode === "fast" ? "복잡한 질문에 더 오래 생각해요" : "빠른 답변으로 전환";
    $("back-local").hidden = !remote;
    $("use-docs").hidden = remote;
    $("attach").hidden = remote;
    $("open-vision").hidden = remote;
    $("workspace").classList.toggle("cloud-mode", remote);
    const info = $("connection");
    info.title = remote ? "외부 API 모델 설정" : "로컬 모델 정보";
    info.replaceChildren(icon(remote ? "cloud" : "lock"), remote ? "외부 API" : "로컬 AI");
    info.onclick = () => remote ? open() : $("model-info").click();
  }

  function use(provider, localMode = mode) {
    mode = localMode;
    selected = provider;
    settings.close();
    picker.close();
    draw();
    input.focus();
  }
  function resetRemote() {
    if (selected) {
      selected = null;
      draw();
    }
  }

  function option(title, hint, symbol, active, handler) {
    const button = el("button", "model-option");
    const glyph = el("span", "model-glyph");
    glyph.append(icon(symbol));
    const copy = el("span", "model-copy");
    copy.append(el("strong", "", title), el("small", "", hint));
    button.append(glyph, copy);
    if (active) button.append(icon("check"));
    button.setAttribute("aria-pressed", String(active));
    button.onclick = handler;
    return button;
  }
  function render() {
    const local = $("local-models"), api = $("api-models");
    const fast = option("빠른 답변", catalog.ready ? catalog.local + " · 일상 대화와 글쓰기" : "설치가 필요해요",
      "chip", !selected && mode === "fast", () => use(null, "fast"));
    fast.id = "local-fast";
    const deep = option("심층 사고", catalog.deep ? "수학·코드·복잡한 문제를 깊이 풀어요" : "기본 Qwen3 8B에서 사용할 수 있어요",
      "spark", !selected && mode === "deep", () => use(null, "deep"));
    deep.id = "local-deep";
    deep.disabled = !catalog.deep;
    const auto = option("자동 선택", "수식은 로컬 계산기로, 복잡한 조건과 코드 검토는 심층 사고로", "adjust",
      !selected && mode === "auto", () => use(null, "auto"));
    auto.id = "local-auto";
    auto.disabled = !catalog.deep;
    const verify = option("검토 답변", "초안을 쓴 뒤 한 번 더 검토해요. 시간이 더 걸려요.",
      "eye", !selected && mode === "review", () => use(null, "review"));
    verify.id = "local-review";
    verify.disabled = !catalog.deep;
    local.replaceChildren(fast, deep, auto, verify);
    api.replaceChildren();
    for (const p of catalog.providers) {
      const row = el("div", "provider-row");
      const status = sessions.has(p.id) ? "임시 키" : p.configured ? "환경 변수" : "키 연결";
      const button = option(p.label, modelId(p) + " · " + status, "cloud", selected?.id === p.id,
        () => connected(p) ? use(p) : configure(p));
      button.id = "use-" + p.id;
      const edit = iconButton("adjust", p.label + " 연결 설정", () => configure(p));
      edit.id = "edit-" + p.id;
      row.append(button, edit);
      api.append(row);
    }
  }

  async function refreshCatalog() {
    catalog = await request("models");
    if (!catalog.deep) mode = "fast";
    draw();
    render();
  }

  function open() {
    if (busy()) return;
    errorText("models-error");
    picker.showModal();
    if (catalog) render();
    refreshCatalog().catch(error => errorText("models-error", error.message));
  }
  $("choose-model").onclick = open;
  $("back-local").onclick = () => { if (!busy()) use(null); };
  $("quick-depth").onclick = () => {
    if (!busy() && catalog?.deep) use(null, mode === "fast" ? "deep" : "fast");
  };

  function configure(p) {
    editing = p;
    name.value = modelId(p);
    key.value = "";
    key.required = !connected(p);
    key.placeholder = connected(p) ? "비워 두면 기존 키 사용" : "제공사에서 발급받은 키";
    $("provider-title").textContent = p.label + " API 연결";
    $("forget-key").hidden = !sessions.has(p.id);
    $("key-info").textContent = p.configured ? "서버에서 " + p.variable + " 환경 변수를 찾았어요."
      : "서버를 시작할 때 " + p.variable + " 환경 변수로도 연결할 수 있어요.";
    errorText("provider-error");
    settings.showModal();
    if (key.required) key.focus();
  }
  settings.onclose = () => { key.value = ""; };
  $("default-model").onclick = () => { name.value = editing.model; };

  async function forget(token) {
    await request("model-sessions", "DELETE", null, null, {"X-Sua-Session":token});
  }
  async function changeKey(remove) {
    if (submit.disabled) return;
    const p = editing, model = name.value.trim(), old = sessions.get(p.id);
    const credential = key.value.trim();
    key.value = "";
    const prefix = {openai:/^(gpt-|o[134])/, gemini:/^gemini-/, anthropic:/^claude-/};
    if (!remove && (!prefix[p.id].test(model) || !/^[A-Za-z0-9._-]{2,96}$/.test(model))) {
      return errorText("provider-error", "선택한 제공사의 모델 ID를 확인해 주세요.");
    }
    submit.disabled = true;
    settings.inert = true;
    settings.oncancel = event => event.preventDefault();
    try {
      if (remove) {
        await forget(old);
        sessions.delete(p.id);
        if (selected?.id === p.id) resetRemote();
        settings.close();
        render();
      } else {
        if (credential) {
          const result = await request("model-sessions", "POST", {provider:p.id, key:credential});
          sessions.set(p.id, result.session);
          if (old) forget(old).catch(() => toast("이전 임시 키는 만료 시 해제돼요."));
        }
        if (!connected(p)) return errorText("provider-error", "API 키를 입력해 주세요.");
        names.set(p.id, model);
        use(p);
      }
    } catch (error) {
      errorText("provider-error", error.message);
    } finally {
      settings.inert = false;
      settings.oncancel = null;
      submit.disabled = false;
    }
  }
  $("provider-form").onsubmit = event => { event.preventDefault(); changeKey(false); };
  $("forget-key").onclick = () => changeKey(true);

  function confirm(message) {
    if (!selected) return {mode};
    const p = selected, model = modelId(p), messages = $("messages");
    const session = sessions.get(p.id);
    const canContinue = messages.lastElementChild?.dataset.modelTag === tag();
    const count = messages.childElementCount;
    const include = $("continue-remote");
    const preview = $("outgoing-history"), button = $("confirm-cloud");
    const content = preview.querySelector("div");
    let revision = 0;
    preview.hidden = true;
    preview.open = false;
    button.disabled = false;
    errorText("history-error");
    include.checked = false;
    include.onchange = async () => {
      const version = ++revision;
      errorText("history-error");
      preview.hidden = true;
      content.replaceChildren();
      button.disabled = include.checked;
      if (!include.checked) return;
      try {
        const context = await request("chats/" + state.current + "/external-context");
        if (version !== revision) return;
        if (context.history_length !== count || context.model_tag !== tag()) {
          throw new Error("대화가 변경됐어요. 대화를 다시 열어 확인해 주세요.");
        }
        if (!context.turns.length) throw new Error("직전 문답이 너무 길어요. 이번 질문만 보낼 수 있어요.");
        preview.querySelector("summary").textContent = "함께 보낼 문답 " + context.turns.length / 2 + "쌍 확인";
        for (const turn of context.turns) {
          content.append(el("strong", "", turn.role === "user" ? "나" : p.label), turn.content);
        }
        preview.hidden = false;
        button.disabled = false;
      } catch (error) {
        if (version === revision) errorText("history-error", error.message);
      }
    };
    $("continue-label").hidden = $("continue-hint").hidden = !canContinue;
    $("cloud-target").textContent = p.label + " · " + model;
    $("outgoing-question").textContent = message;
    button.textContent = p.label + "에 전송";
    review.returnValue = "";
    review.showModal();
    return new Promise(resolve => {
      review.onclose = () => {
        revision++;
        include.onchange = null;
        content.replaceChildren();
        $("outgoing-question").textContent = "";
        input.focus();
        if (button.disabled || review.returnValue !== "send" || selected !== p) return resolve(null);
        const remote = {provider:p.id, model, session, confirmed:true};
        if (canContinue && include.checked) remote.history_length = count;
        resolve({remote});
      };
    });
  }

  function progress(actual) {
    if (selected) return selected.label + " 응답 대기 중";
    return actual === "local:deep" ? "수아가 문제를 검토하고 있어요" : "로컬 답변 준비 중";
  }

  async function comparisonChoices() {
    await refreshCatalog();
    const targets = ["fast", "deep"].map(id => ({
      id, name:label("local:" + id), ready:id === "fast" ? catalog.ready : catalog.deep,
      payload:() => ({mode:id}), choose:() => use(null, id)
    }));
    for (const p of catalog.providers) {
      const model = modelId(p);
      targets.push({
        id:p.id, name:label(p.id + ":" + model), ready:connected(p), external:true,
        payload:() => ({remote:{provider:p.id, model, session:sessions.get(p.id), confirmed:true}}),
        choose:() => use(p)
      });
    }
    return targets;
  }
  refreshCatalog().catch(() => {});
  return {tag, label, confirm, resetRemote, progress, comparisonChoices};
})();
