"use strict";

// These controls call only the same-origin service. A task is previewed first,
// and the execution request identifies only the plan that was reviewed.
const features = (() => {
  const agent = $("agent");
  const editor = $("task-editor");
  let plan, planning, remaining, draft, projectId, executing = false;
  const aliases = {
    files:"/files", read:"/read memo.md", write:"/write memo.md | 저장할 내용",
    index:"/index memo.md", launch:"/launch 계산기", search:"/search 검색어",
    collect:"/collect 검색어", blender:"/blender 구", comfy:"/comfy",
    workflow:"/workflow name.json"
  };
  function taskPage(page, title) {
    for (const section of ["task-request", "task-templates", "task-review", "task-revision", "task-output"]) {
      $(section).hidden = page !== section;
    }
    $("agent-title").textContent = title;
    errorText("task-error");
    agent.scrollTop = 0;
  }

  $("open-agent").onclick = async () => {
    if (busy()) return;
    stopSpeech();
    projectId = state.projectId;
    const scope = projectId ? "프로젝트 · " + $("project-indicator").querySelector("span").textContent : "일반 대화";
    $("template-scope").textContent = scope;
    $("template-warning").textContent = "양식은 ‘" + scope + "’에서만 보여요. 작업 폴더와 보관함은 모든 공간에서 공유해요. "
      + "파일명과 작성할 본문을 이 PC에 저장하니 민감한 내용은 빼 주세요.";
    taskPage("task-request", "작업 요청");
    $("plan-task").textContent = "계획 확인";
    $("open-templates").disabled = $("plan-task").disabled = true;
    $("task-message").value = "";
    $("task-workspace").textContent = "도구를 확인하고 있어요.";
    $("tool-list").replaceChildren();
    agent.querySelector("details").open = false;
    agent.showModal();
    $("task-message").focus();
    const controller = planning = new AbortController();
    try {
      const {tools, workspace, workflows = []} = await request("tools", "GET", undefined, controller.signal);
      $("task-workspace").textContent = "작업 폴더 · " + workspace;
      for (const tool of tools) {
        const entry = el("dd", "", tool.description);
        entry.append(el("code", "", aliases[tool.name] || "/" + tool.name));
        $("tool-list").append(el("dt", "", tool.title), entry);
      }
      $("tool-list").append(el("dt", "", "등록된 ComfyUI 워크플로"),
        el("dd", "", workflows.length ? workflows.join(" · ") : "등록된 워크플로가 없어요."));
      $("open-templates").disabled = $("plan-task").disabled = false;
    } catch (error) {
      if (controller.signal.aborted) return;
      $("task-workspace").textContent = "";
      errorText("task-error", error.message);
    }
  };
  document.querySelectorAll("#examples button").forEach(button => button.onclick = () => {
    $("task-message").value = button.dataset.task;
    $("task-message").focus();
  });
  agent.oncancel = event => { if (executing) event.preventDefault(); };
  agent.onclose = () => {
    planning?.abort();
    plan = remaining = draft = null;
    $("task-templates").inert = $("task-review").inert = false;
    $("template-list").replaceChildren();
    $("template-name").value = $("template-saved").textContent = "";
    $("task-revision").onsubmit = $("view-task").onclick = null;
    editor.replaceChildren();
    $("task-message").value = "";
    $("task-steps").replaceChildren();
    $("task-results").replaceChildren();
  };
  $("cancel-task").onclick = () => agent.close();

  // A template is an editable draft, never an executable plan.
  function templateQuery() {
    return projectId ? "?project_id=" + encodeURIComponent(projectId) : "";
  }

  async function templateAction(page, operation) {
    if (page.inert || executing) return;
    const controller = planning = new AbortController();
    page.inert = true;
    errorText("task-error");
    try {
      await operation(controller.signal);
    } catch (error) {
      if (controller.signal.aborted) return;
      if (page === $("task-templates") && !$("template-list").childElementCount) $("template-count").textContent = "";
      errorText("task-error", error.message);
    } finally {
      if (planning === controller) page.inert = false;
    }
  }

  function showTemplates(items) {
    const list = $("template-list");
    list.replaceChildren();
    $("template-count").textContent = items.length + " / 32개";
    if (!items.length) list.append(el("div", "empty", "저장한 작업 양식이 없어요."));
    for (const item of items) {
      const path = "task-templates/" + item.id;
      const row = el("div", "template-row");
      const open = el("button", "open-template");
      open.append(el("strong", "", item.name), el("span", "", item.step_count + "단계"));
      open.onclick = () => templateAction($("task-templates"), async signal => {
        const result = await request(path + "/load", "POST", {project_id:projectId}, signal);
        if (signal.aborted) return;
        draft = result;
        editSteps();
      });
      const remove = iconButton("delete", item.name + " 양식 삭제", () => {
        const cancel = el("button", "secondary", "취소"), confirm = el("button", "primary danger", "양식 삭제");
        cancel.onclick = () => { row.replaceChildren(open, remove); open.focus(); };
        confirm.onclick = () => templateAction($("task-templates"), async signal => {
          await request(path + templateQuery(), "DELETE", undefined, signal);
          if (!signal.aborted) showTemplates(items.filter(other => other.id !== item.id));
        });
        row.replaceChildren(el("strong", "", "‘" + item.name + "’ 양식을 삭제할까요?"), cancel, confirm);
        cancel.focus();
      });
      row.append(open, remove);
      list.append(row);
    }
  }

  $("open-templates").onclick = () => {
    taskPage("task-templates", "저장한 작업 양식");
    $("template-list").replaceChildren();
    $("template-count").textContent = "불러오는 중…";
    templateAction($("task-templates"), async signal => {
      const items = await request("task-templates" + templateQuery(), "GET", undefined, signal);
      if (!signal.aborted) showTemplates(items);
    });
  };
  $("close-templates").onclick = () => {
    taskPage("task-request", "작업 요청");
    $("task-message").focus();
  };
  $("save-template").onsubmit = event => {
    event.preventDefault();
    if (!plan) return;
    const name = $("template-name").value.trim();
    if (!name) return errorText("task-error", "양식 이름을 입력해 주세요.");
    templateAction($("task-review"), async signal => {
      await request("task-templates", "POST", {name, plan_id:plan.id, project_id:projectId}, signal);
      if (signal.aborted) return;
      $("template-save").hidden = true;
      $("template-saved").textContent = "‘" + name + "’ 양식을 저장했어요. 아직 실행하지 않았어요.";
      $("template-saved").hidden = false;
    });
  };

  function showPlan(result) {
    const list = $("task-steps"), warnings = new Set();
    list.replaceChildren();
    result.steps.forEach((step, index) => {
      const block = el("section", "task-block");
      const header = el("div", "step-header");
      header.append(el("span", "step-number", index + 1), el("strong", "", step.title));
      block.append(header);
      if (step.argument) block.append(el("bdi", "step-target", step.argument));
      if (step.content) block.append(el("pre", "", step.content));
      if (["search", "collect"].includes(step.tool)) {
        warnings.add("위 검색어를 DuckDuckGo에 전송하며, 검색이 안 되면 한국어 위키백과에도 전송해요.");
      }
      if (step.tool === "workflow") warnings.add("등록한 워크플로가 그대로 실행돼요. 신뢰하는 파일인지 확인하세요.");
      if (step.tool === "write") warnings.add("새 파일만 만들고 같은 이름의 파일은 덮어쓰지 않아요.");
      list.append(block);
    });
    warnings.add("승인한 순서대로 실행하고 실패하면 멈춰요. 계획은 5분 동안 유효해요.");
    $("task-notice").textContent = [...warnings].join(" ");
    plan = result;
    remaining = draft = null;
    $("template-save").open = false;
    $("template-save").hidden = !result.steps.every(s => ["files", "read", "write", "index"].includes(s.tool));
    $("template-name").value = "";
    $("template-saved").hidden = true;
    $("task-revision").onsubmit = null;
    editor.replaceChildren();
    taskPage("task-review", "실행 계획 확인");
    $("cancel-task").focus({preventScroll:true});
  }

  async function preview(path, payload, button) {
    const controller = planning = new AbortController();
    const label = button.textContent;
    $("open-templates").disabled = true;
    button.disabled = editor.disabled = $("discard-edit").disabled = true;
    button.textContent = "계획 준비 중…";
    errorText("task-error");
    try {
      const result = await request(path, "POST", payload, controller.signal);
      if (controller.signal.aborted) return;
      if (!result.id || !result.steps.length) throw new Error("실행할 수 있는 단계가 없어요.");
      showPlan(result);
    } catch (error) {
      if (!controller.signal.aborted) errorText("task-error", error.message);
    } finally {
      if (controller === planning) {
        $("open-templates").disabled = false;
        button.disabled = editor.disabled = $("discard-edit").disabled = false;
        button.textContent = label;
      }
    }
  }

  $("task-request").onsubmit = event => {
    event.preventDefault();
    const message = $("task-message").value.trim();
    if ($("plan-task").disabled) return;
    if (!message) return errorText("task-error", "작업 내용을 입력해 주세요.");
    preview("plan", {message, project_id:projectId}, $("plan-task"));
  };

  // Keep the server index when moving a row. No free-form tool names, output
  // text or generated commands enter the revision request.
  function editSteps() {
    const source = draft || remaining || plan;
    if (!source || executing) return;
    editor.replaceChildren();
    const edits = source.steps.map((_, index) => ({index}));
    function draw(focus = 0) {
      editor.replaceChildren();
      edits.forEach((edit, pos) => {
        const step = source.steps[edit.index];
        const block = el("section", "task-block");
        block.tabIndex = -1;
        block.setAttribute("aria-label", (pos + 1) + "단계 " + step.title);
        const header = el("div", "step-header");
        header.append(el("span", "step-number", pos + 1), el("strong", "", step.title));
        const controls = el("div", "step-controls");
        function action(icon, title, disabled, move) {
          const button = iconButton(icon, (pos + 1) + "단계 " + title, () => {
            edits.splice(pos, 1);
            if (move) edits.splice(pos + move, 0, edit);
            draw(Math.min(pos + move, edits.length - 1));
          });
          button.disabled = disabled;
          controls.append(button);
        }
        action("up", "위로", pos === 0, -1);
        action("down", "아래로", pos === edits.length - 1, 1);
        action("delete", "제외", edits.length === 1, 0);
        header.append(controls);
        block.append(header);
        function field(key, label, multiline = false) {
          const wrap = el("label", "", label);
          const input = el(multiline ? "textarea" : "input");
          input.required = true;
          input.maxLength = multiline ? 4000 : 200;
          input.value = edit[key] ?? step[key];
          input.oninput = () => { edit[key] = input.value; };
          wrap.append(input);
          block.append(wrap);
        }
        if (step.tool === "workflow") block.append(el("bdi", "step-target", step.argument));
        else if (step.argument) {
          field("argument", ["search", "collect"].includes(step.tool) ? "검색어" : "대상");
        }
        if (step.tool === "write") field("content", "저장할 내용", true);
        editor.append(block);
      });
      editor.children[focus].focus();
    }
    $("edit-guidance").textContent = draft
      ? "저장한 양식은 바뀌지 않아요. 작성할 파일이 이미 있다면 관련 단계의 파일명을 모두 바꾸세요."
      : remaining
      ? "완료한 단계는 제외했어요. 실패한 단계가 일부 실행됐을 수 있어요. 결과를 확인한 후 다시 승인하세요."
      : "순서를 바꾸거나 단계를 제외하고, 대상과 내용을 수정하세요. 같은 파일을 쓰고 읽는다면 두 단계의 파일명을 맞춰 주세요.";
    taskPage("task-revision", draft ? "작업 양식 편집" : remaining ? "남은 단계 편집" : "단계 편집");
    draw();
    agent.scrollTop = 0;
    $("task-revision").onsubmit = event => {
      event.preventDefault();
      if (!$("review-edit").disabled) preview("plan/revise", {id:source.id, edits}, $("review-edit"));
    };
  }
  $("edit-task").onclick = $("resume-task").onclick = editSteps;
  $("discard-edit").onclick = () => {
    $("task-revision").onsubmit = null;
    editor.replaceChildren();
    if (draft) {
      draft = null;
      taskPage("task-templates", "저장한 작업 양식");
      $("close-templates").focus();
      return;
    }
    if (remaining) taskPage("task-output", "작업 결과");
    else taskPage("task-review", "실행 계획 확인");
    $(remaining ? "resume-task" : "edit-task").focus();
  };

  function showResults(results, steps) {
    const list = $("task-results");
    list.replaceChildren();
    for (const [i, result] of results.entries()) {
      const block = el("section", result.ok ? "task-block" : "task-block failed");
      const status = result.ok ? "완료" : "실패";
      block.append(el("strong", "", (i + 1) + "단계 " + status + " · " + result.title));
      if (steps[i].argument) block.append(el("bdi", "result-target", steps[i].argument));
      block.append(el("div", "result-body", result.text));
      for (const link of result.links || []) {
        let url;
        try { url = new URL(link.url); } catch { continue; }
        if (!["http:", "https:"].includes(url.protocol) || url.username || url.password) continue;
        const anchor = el("a", "", link.title || url.hostname);
        anchor.href = url.href;
        anchor.title = url.href;
        anchor.target = "_blank";
        anchor.rel = "noopener noreferrer";
        block.append(anchor);
      }
      list.append(block);
    }
  }

  $("execute-task").onclick = async () => {
    if (executing || !plan) return;
    const {id, steps} = plan;
    plan = null;
    executing = true;
    $("execute-task").disabled = $("edit-task").disabled =
      $("cancel-task").disabled = agent.querySelector(".dismiss").disabled = true;
    $("execute-task").textContent = "실행 중…";
    try {
      const result = await request("execute", "POST", {id, chat_id:state.current, project_id:state.projectId});
      remaining = result.remaining;
      $("task-message").value = "";
      $("resume-task").hidden = !remaining;
      const count = result.results.length;
      $("task-progress").textContent = remaining
        ? count + "단계에서 멈췄어요. 완료 " + (count - 1) + "개 · 미실행 " + (steps.length - count)
          + "개. 이 창에서 5분 안에 남은 단계의 새 계획을 확인하세요."
        : steps.length + "개 단계를 모두 마쳤어요.";
      refresh("documents").catch(error => notice(error.message));
      await openChat(result.chat_id);
      showResults(result.results, steps);
      taskPage("task-output", "작업 결과");
      $("view-task").onclick = () => {
        agent.close();
        if (state.current !== result.chat_id) openChat(result.chat_id);
      };
    } catch (error) {
      $("task-message").value = "";
      taskPage("task-request", "작업 요청");
      errorText("task-error", error.message + " 실행 기록을 확인한 뒤 새로 계획해 주세요.");
    } finally {
      executing = false;
      $("execute-task").disabled = $("edit-task").disabled =
        $("cancel-task").disabled = agent.querySelector(".dismiss").disabled = false;
      $("execute-task").textContent = "승인하고 실행";
      refresh("chats").catch(error => notice(error.message));
    }
  };

  // Export is opt-in per turn, with a complete preview. Re-read the selected
  // question and answer before saving in case another tab changed the chat.
  function datasetButton(pair, text) {
    const button = iconButton("bookmark", "학습 자료에 추가", () => {
      const dialog = $("pair");
      const save = $("confirm-pair");
      const {chat_id, index, question} = pair;
      $("pair-preview").replaceChildren(el("dt", "", "질문"), el("dd", "", question),
        el("dt", "", "답변"), el("dd", "", text));
      $("pair-preview").scrollTop = 0;
      errorText("pair-error");
      dialog.showModal();
      save.onclick = async () => {
        save.disabled = true;
        try {
          const {messages} = await request("chats/" + chat_id);
          if (!dialog.open) return;
          if (messages[index - 1]?.content !== question || messages[index]?.content !== text) {
            throw new Error("대화가 변경됐어요. 다시 열어 확인해 주세요.");
          }
          const {count} = await request("dataset", "POST", {chat_id, index});
          button.disabled = true;
          button.title = "학습 자료에 저장됨";
          dialog.close();
          toast("학습 자료에 저장했어요. 총 " + count + "쌍");
        } catch (error) { errorText("pair-error", error.message); }
        finally { save.disabled = false; }
      };
    });
    button.classList.add("save-pair");
    return button;
  }

  const maxBytes = 8 * 1024 * 1024;
  const media = {vision:false, tts:false, stt:false};
  function setMediaStatus(available) {
    Object.assign(media, available);
    $("open-vision").disabled = !media.vision;
    $("open-vision").title = media.vision ? "이미지 질문" : "이미지 분석 모델을 사용할 수 없어요.";
    const micAvailable = media.stt && navigator.mediaDevices?.getUserMedia &&
      window.MediaRecorder?.isTypeSupported("audio/webm");
    $("microphone").disabled = !micAvailable;
    $("microphone").title = micAvailable ? "음성 입력" : "이 환경에서 음성 입력을 사용할 수 없어요.";
    document.querySelectorAll(".speak").forEach(b => b.hidden = !media.tts);
  }
  request("media").then(setMediaStatus).catch(() => setMediaStatus({}));

  function encodeFile(file) {
    if (file.size > maxBytes) throw new Error("8MB 이하의 파일을 선택해 주세요.");
    if (!file.size) throw new Error("읽을 내용이 없어요.");
    return new Promise((resolve, reject) => {
      const reader = new FileReader();
      reader.onload = () => resolve(reader.result.split(",")[1]);
      reader.onerror = () => reject(new Error("파일을 읽지 못했어요."));
      reader.readAsDataURL(file);
    });
  }
  function toComposer(text) {
    const value = (input.value ? input.value + "\n" : "") + text;
    if (value.length > input.maxLength) return false;
    input.value = value;
    resizeInput();
    input.focus();
    return true;
  }

  const vision = $("vision");
  let analyzing;
  function visionBusy(on) {
    $("vision-submit").disabled = $("vision-question").disabled = $("vision-file").disabled = on;
    $("vision-submit").textContent = on ? "분석 중…" : "질문하기";
  }
  $("open-vision").onclick = () => {
    if (busy()) return;
    stopSpeech();
    vision.showModal();
  };
  vision.onclose = () => {
    analyzing?.abort();
    visionBusy(false);
    $("vision-form").reset();
    $("vision-result").hidden = true;
    $("vision-answer").textContent = "";
    errorText("vision-error");
  };
  $("vision-form").oninput = () => {
    $("vision-result").hidden = true;
    errorText("vision-error");
  };
  $("vision-form").onsubmit = async event => {
    event.preventDefault();
    const file = $("vision-file").files[0];
    const question = $("vision-question").value.trim();
    if (!question) return errorText("vision-error", "이미지에 대해 질문해 주세요.");
    if (!file || !["image/png", "image/jpeg"].includes(file.type)) {
      return errorText("vision-error", "PNG 또는 JPEG 파일을 선택해 주세요.");
    }
    const controller = analyzing = new AbortController();
    visionBusy(true);
    errorText("vision-error");
    $("vision-result").hidden = true;
    try {
      const image = await encodeFile(file);
      const {text} = await request("vision", "POST", {image, question}, controller.signal);
      $("vision-answer").textContent = text;
      $("vision-result").hidden = false;
      $("vision-result").scrollIntoView({block:"nearest"});
    } catch (error) {
      if (!controller.signal.aborted) errorText("vision-error", error.message);
    } finally { if (!controller.signal.aborted) visionBusy(false); }
  };
  $("copy-vision").onclick = async () => {
    try {
      await navigator.clipboard.writeText($("vision-answer").textContent);
      $("copy-vision").textContent = "복사 완료";
      setTimeout(() => $("copy-vision").textContent = "복사", 1500);
    } catch { errorText("vision-error", "클립보드 권한을 확인해 주세요."); }
  };
  $("use-vision").onclick = () => {
    if (!toComposer($("vision-answer").textContent)) {
      return errorText("vision-error", "메시지가 4,000자를 넘어요. 필요한 부분만 복사해 주세요.");
    }
    vision.close();
    input.focus();
  };

  let speech;
  function stopSpeech() {
    if (!speech) return;
    const {controller, button, audio, url} = speech;
    speech = null;
    controller.abort();
    audio?.pause();
    if (url) URL.revokeObjectURL(url);
    button.setAttribute("aria-pressed", "false");
    button.title = "답변 듣기";
    button.setAttribute("aria-label", button.title);
    button.replaceChildren(icon("volume"));
  }
  async function speak(button, text) {
    const same = speech?.button === button;
    stopSpeech();
    if (same || state.voiceBusy) return;
    const current = speech = {button, controller:new AbortController()};
    button.setAttribute("aria-pressed", "true");
    button.title = "읽기 중지";
    button.setAttribute("aria-label", button.title);
    button.replaceChildren(icon("stop"));
    const next = async () => {
      if (speech !== current) return;
      if (!text) return stopSpeech();
      if (current.url) URL.revokeObjectURL(current.url);
      let end = Math.min(4000, text.length);
      if (end < text.length) {
        const space = Math.max(text.lastIndexOf(" ", end), text.lastIndexOf("\n", end));
        if (space > 2000) end = space;
        if (/[\uD800-\uDBFF]/.test(text[end - 1])) end--;
      }
      const segment = text.slice(0, end);
      text = text.slice(end).trimStart();
      try {
        const wav = await request("speak", "POST", {text:segment}, current.controller.signal);
        if (speech !== current) return;
        current.url = URL.createObjectURL(wav);
        current.audio = new Audio(current.url);
        current.audio.onended = next;
        current.audio.onerror = () => {
          if (speech === current) { stopSpeech(); notice("음성을 재생하지 못했어요."); }
        };
        await current.audio.play();
      } catch (error) {
        if (speech === current) {
          stopSpeech();
          notice(error.name === "NotAllowedError" ? "브라우저에서 소리 재생을 허용해 주세요." : error.message);
        }
      }
    };
    await next();
  }

  function addActions(actions, text, pair) {
    const speaker = iconButton("volume", "답변 듣기", () => speak(speaker, text));
    speaker.classList.add("speak");
    speaker.setAttribute("aria-pressed", "false");
    speaker.hidden = !media.tts;
    actions.append(speaker);
    if (pair && !text.startsWith("[작업 결과]") && !pair.question.startsWith("[작업] ") &&
        !/\[응답 (중지|실패|오류)\]|\[답변 길이 제한/.test(text)) {
      actions.append(datasetButton(pair, text.trim()));
    }
  }

  let recording;
  const mic = $("microphone");
  function voiceStatus(label, active = false) {
    state.voiceBusy = Boolean(label);
    $("voice-status").hidden = !label;
    $("voice-status").textContent = label;
    mic.disabled = state.voiceBusy && !active;
    mic.classList.toggle("recording", active);
    mic.title = active ? "녹음 중지 및 변환" : "음성 입력";
    mic.setAttribute("aria-label", mic.title);
    mic.replaceChildren(icon(active ? "stop" : "mic"));
    resizeInput();
  }
  function stopRecording(discard = false) {
    if (!recording) return;
    clearTimeout(recording.timer);
    if (discard) recording.controller.abort();
    if (recording.recorder?.state === "recording") recording.recorder.stop();
    recording.stream?.getTracks().forEach(track => track.stop());
  }
  function finishRecording(session) {
    clearTimeout(session.timer);
    session.stream?.getTracks().forEach(track => track.stop());
    if (recording === session) {
      recording = null;
      voiceStatus("");
    }
  }
  async function transcribe(session, chunks) {
    clearTimeout(session.timer);
    const {signal} = session.controller;
    session.stream.getTracks().forEach(track => track.stop());
    try {
      if (signal.aborted) return;
      voiceStatus("음성을 글로 변환하고 있어요. Esc 키로 취소할 수 있어요.");
      const audio = await encodeFile(new Blob(chunks, {type:"audio/webm"}));
      const {text} = await request("transcribe", "POST", {audio}, signal);
      if (!text?.trim()) throw new Error("음성이 들리지 않았어요. 다시 녹음해 주세요.");
      if (!toComposer(text)) {
        const dialog = el("dialog");
        const close = el("button", "secondary", "닫기");
        close.onclick = () => dialog.close();
        dialog.onclose = () => dialog.remove();
        const transcript = el("textarea");
        transcript.value = text;
        transcript.readOnly = true;
        transcript.rows = 6;
        transcript.setAttribute("aria-label", "음성 인식 결과");
        dialog.append(el("h2", "", "음성 인식 결과"),
          el("p", "", "메시지가 4,000자를 넘어요. 필요한 부분만 복사해 주세요."), transcript, close);
        document.body.append(dialog);
        dialog.showModal();
      }
    } catch (error) {
      if (!signal.aborted) notice(error.message);
    } finally { finishRecording(session); }
  }
  mic.onclick = async () => {
    if (recording) return stopRecording();
    if (busy()) return;
    notice();
    stopSpeech();
    const session = recording = {controller:new AbortController()};
    voiceStatus("마이크 권한을 확인하고 있어요.");
    try {
      session.stream = await navigator.mediaDevices.getUserMedia({audio:true});
      if (session.controller.signal.aborted) return finishRecording(session);
      const recorder = session.recorder = new MediaRecorder(session.stream, {mimeType:"audio/webm"});
      let bytes = 0;
      const chunks = [];
      recorder.ondataavailable = event => {
        if (session.controller.signal.aborted || !event.data.size) return;
        bytes += event.data.size;
        if (bytes > maxBytes) {
          stopRecording(true);
          notice("녹음이 8MB를 넘었어요. 더 짧게 녹음해 주세요.");
        } else chunks.push(event.data);
      };
      recorder.onerror = () => {
        stopRecording(true);
        finishRecording(session);
        notice("녹음 중 오류가 발생했어요.");
      };
      recorder.onstop = () => transcribe(session, chunks);
      recorder.start(1000);
      // Leave a short margin below the server's 120-second decoded audio limit.
      session.timer = setTimeout(() => {
        if (recording === session) stopRecording();
      }, 118000);
      voiceStatus("녹음 중 · 중지하거나 약 2분이 지나면 글로 변환해요. Esc 키로 취소해요.", true);
    } catch {
      finishRecording(session);
      if (!session.controller.signal.aborted) notice("마이크와 브라우저의 녹음 권한을 확인해 주세요.");
    }
  };
  document.addEventListener("keydown", event => {
    if (event.key !== "Escape" || document.querySelector("dialog[open]")) return;
    if (recording) {
      stopRecording(true);
      finishRecording(recording);
    }
    stopSpeech();
  });
  window.addEventListener("pagehide", () => {
    stopRecording(true);
    stopSpeech();
  });
  return {addActions, stopSpeech};
})();
