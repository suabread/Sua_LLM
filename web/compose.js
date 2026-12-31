"use strict";

// Inserting a prompt only changes this tab's draft. Submission stays in app.js.
(() => {
  const starters = $("starters");
  const examples = [
    ["edit", "문장을 간결하게"],
    ["ideas", "새로운 관점 5개"],
    ["code", "동작 원리와 개선점"],
    ["plan", "단계별 준비물"],
  ].map(([slug, hint], index) => {
    const button = starters.children[index];
    const name = button.textContent.trim();
    const item = {slug, name, hint, text:button.dataset.text, glyph:button.querySelector("svg")};
    button.replaceChildren(...label(item));
    button.setAttribute("aria-label", name);
    button.title = "/" + slug + " · " + item.text;
    button.onclick = () => insert(item);
    return item;
  });
  examples.push(
    {slug:"summary", name:"요약하기", hint:"핵심만 세 줄로", glyph:icon("document"),
      text:"다음 내용에서 핵심만 세 줄로 요약해 줘."},
    {slug:"translate", name:"번역하기", hint:"한국어와 영어", glyph:icon("chat"),
      text:"다음 글을 한국어면 영어로, 영어면 한국어로 자연스럽게 번역해 줘."},
    {slug:"compare", name:"비교하기", hint:"장단점을 표로", glyph:icon("adjust"),
      text:"다음 선택지의 장점과 단점을 같은 기준으로 비교해 표로 보여 줘."},
    {slug:"explain", name:"쉽게 설명하기", hint:"예시를 곁들여", glyph:icon("spark"),
      text:"다음 개념을 처음 배우는 사람이 이해할 수 있게 쉬운 예시와 함께 설명해 줘."},
    {slug:"meeting", name:"회의록 정리", hint:"결정 사항과 할 일", glyph:icon("notepad"),
      text:"다음 회의 내용을 결정 사항과 할 일로 나눠 정리해 줘. 담당자와 기한은 명시된 경우에만 적어 줘."}
  );

  function label(item) {
    const badge = el("span", "example-icon " + item.slug);
    badge.append(item.glyph.cloneNode(true));
    badge.firstChild.setAttribute("aria-hidden", "true");
    const caption = el("span", "example-label", item.name);
    caption.append(el("small", "", item.hint));
    return [badge, caption];
  }

  const more = el("button", "", "더 보기");
  more.id = "more-prompts";
  more.prepend(icon("dots"));
  more.append(el("kbd", "", "/"));
  more.setAttribute("aria-label", "질문 예시 더 보기");
  more.title = "빈 입력창에 /를 입력해 질문 예시 찾기";
  starters.append(more);
  const key = el("dd");
  key.append(el("kbd", "", "/"));
  $("key-guide").querySelector("dl").append(el("dt", "", "빈 입력창에서 질문 예시 찾기"), key);

  const panel = el("section"), list = el("div"), heading = el("div", "example-heading", "질문 예시");
  panel.id = "prompt-palette";
  panel.hidden = true;
  heading.append(el("span", "", "↑↓ 이동   Enter 선택"), iconButton("close", "질문 예시 닫기", close));
  list.id = "prompt-choices";
  list.setAttribute("role", "listbox");
  list.setAttribute("aria-label", "질문 예시");
  panel.append(heading, list);
  document.body.append(panel);
  input.setAttribute("aria-autocomplete", "list");
  input.setAttribute("aria-controls", list.id);
  more.setAttribute("aria-controls", list.id);
  more.setAttribute("aria-expanded", "false");

  let index = 0, choices = [], slash = false;
  function close() {
    panel.hidden = true;
    more.setAttribute("aria-expanded", "false");
    input.removeAttribute("aria-activedescendant");
    slash = false;
  }

  function insert(item) {
    const draft = slash ? "" : input.value;
    close();
    const text = item.text + "\n" + draft;
    if (text.length > input.maxLength) {
      toast("예시를 넣으려면 입력한 내용을 조금 줄여 주세요.");
      return;
    }
    input.value = text;
    resizeInput();
    input.focus();
    input.setSelectionRange(text.length, text.length);
  }

  function position() {
    if (panel.hidden) return;
    const composer = $("composer").getBoundingClientRect();
    const top = visualViewport.offsetTop, bottom = top + visualViewport.height;
    // Prefer the full composer as the anchor so the toolbar stays reachable.
    const box = composer.top - top >= 190 ? composer : input.getBoundingClientRect();
    const above = box.top - top - 16, below = bottom - box.bottom - 16;
    const upwards = above >= 155 || above >= below;
    panel.style.maxHeight = Math.floor(Math.max(0, upwards ? above : below)) + "px";
    panel.style.width = Math.min(420, composer.width) + "px";
    panel.style.left = composer.left + "px";
    panel.style.top = Math.round(upwards ? box.top - panel.offsetHeight - 7 : box.bottom + 7) + "px";
  }

  function select(next) {
    if (!choices.length) return;
    list.children[index].setAttribute("aria-selected", "false");
    index = (next + choices.length) % choices.length;
    const row = list.children[index];
    row.setAttribute("aria-selected", "true");
    input.setAttribute("aria-activedescendant", row.id);
    row.scrollIntoView({block:"nearest"});
  }

  function show(query) {
    slash = query !== undefined;
    const term = (query || "").toLowerCase().replaceAll(" ", "");
    choices = examples.filter(item =>
      item.slug.includes(term) || item.name.replaceAll(" ", "").includes(term));
    index = 0;
    list.replaceChildren();
    input.removeAttribute("aria-activedescendant");
    for (const item of choices) {
      const row = el("div", "example-option");
      row.id = "example-" + item.slug;
      row.setAttribute("role", "option");
      row.setAttribute("aria-selected", "false");
      row.append(...label(item), el("code", "", "/" + item.slug));
      row.onclick = () => insert(item);
      list.append(row);
    }
    if (!choices.length) {
      const empty = el("p", "example-empty", "일치하는 예시가 없어요. Esc로 닫고 그대로 입력할 수 있어요.");
      empty.setAttribute("role", "status");
      list.append(empty);
    }
    panel.hidden = false;
    more.setAttribute("aria-expanded", "true");
    position();
    select(0);
  }

  more.onclick = () => {
    input.focus();
    show();
  };
  input.addEventListener("input", () => {
    const match = /^\/([\p{L}\p{N} ]{0,24})$/u.exec(input.value);
    if (!match || input !== document.activeElement) close();
    else show(match[1]);
  });
  // Intercept palette keys before the normal Enter-to-send handler.
  input.addEventListener("keydown", event => {
    if (event.isComposing || event.keyCode === 229) return;
    if (event.repeat && event.key === "Enter" && !event.shiftKey) {
      event.preventDefault();
      event.stopImmediatePropagation();
      return;
    }
    if (panel.hidden) return;
    if (event.key === "Control" || event.key === "Meta" || event.key === "Alt") return;
    if (event.shiftKey || ((event.ctrlKey || event.metaKey || event.altKey) && event.key !== "Enter")) return close();
    if (!["Escape", "ArrowUp", "ArrowDown", "Enter", "Tab"].includes(event.key)) return;
    if (event.key === "Tab" && !choices.length) return close();
    event.preventDefault();
    event.stopImmediatePropagation();
    if (event.key === "Escape") close();
    else if (event.key === "ArrowUp") select(index - 1);
    else if (event.key === "ArrowDown") select(index + 1);
    else if (choices.length) insert(choices[index]);
  }, true);
  panel.onmousedown = event => event.preventDefault();
  input.addEventListener("blur", close);
  // A tap on Send while choosing a slash shortcut should only fill the draft.
  send.addEventListener("mousedown", event => {
    if (slash && !state.request) event.preventDefault();
  });
  $("composer").addEventListener("submit", event => {
    if (!slash || state.request) return close();
    event.preventDefault();
    event.stopImmediatePropagation();
    if (choices.length) insert(choices[index]);
  }, true);
  window.addEventListener("resize", position);
  visualViewport.addEventListener("resize", position);
  visualViewport.addEventListener("scroll", position);
  new ResizeObserver(() => {
    starters.classList.toggle("long-prompt", input.offsetHeight > 60);
    position();
  }).observe(input);
})();
