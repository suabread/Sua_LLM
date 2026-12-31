"use strict";

const refreshStatus = (() => {
  const panel = $("runtime-panel"), state = $("runtime-state"), message = $("runtime-message");
  const auto = $("runtime-auto"), cpu = $("runtime-cpu"), unload = $("runtime-unload");
  const warm = $("runtime-warm"), cancel = $("runtime-cancel");
  let runtime, ready, warming, pending = false;

  function render() {
    $("refresh").disabled = pending;
    panel.hidden = !runtime;
    if (!runtime) return;
    const disabled = pending || runtime.busy;
    auto.disabled = cpu.disabled = disabled;
    warm.hidden = runtime.running || Boolean(warming);
    warm.disabled = disabled || runtime.running || !ready;
    cancel.hidden = !warming;
    unload.hidden = !runtime.running;
    unload.disabled = disabled || !runtime.running;
    auto.setAttribute("aria-pressed", String(runtime.mode === "auto"));
    cpu.setAttribute("aria-pressed", String(runtime.mode === "cpu"));
    state.dataset.running = String(runtime.running);
    state.textContent = warming ? "불러오는 중…" : runtime.busy ? "작업 중" : runtime.running ? "엔진 실행 중" : "엔진 대기 중";
    $("runtime-memory-hint").textContent = warming ? "최대 2분이 걸릴 수 있어요. 창을 닫으면 불러오기를 취소해요."
      : runtime.running ? "모델 파일과 대화는 유지하고 다음 요청 때 모델을 다시 불러와요."
      : "첫 질문을 보내기 전에 모델을 메모리에 불러와요.";
  }

  async function update(action) {
    if (pending || (action && (!runtime || runtime.busy || action === runtime.mode))) return;
    if (action === "warm") {
      if (!ready || runtime.running) return;
      warming = new AbortController();
    }
    pending = true;
    errorText("runtime-error");
    message.textContent = warming ? "" : action ? "적용 중…" : "상태 확인 중…";
    render();
    try {
      const data = action ? await request("runtime", "POST", {action}, warming?.signal) : await request("status");
      runtime = data.runtime;
      ready = data.ready;
      renderStatus(data);
      message.textContent = runtime?.busy ? "작업이 끝나면 다시 확인하세요."
        : action === "unload" ? "모델을 메모리에서 내렸어요."
        : action === "warm" ? "모델을 미리 불러왔어요."
        : action ? "실행 장치를 변경했어요." : "";
    } catch (error) {
      message.textContent = "";
      if (warming?.signal.aborted) {
        message.textContent = "불러오기를 취소했어요.";
      } else if (action) {
        errorText("runtime-error", error.message);
        if (error.status === 409) runtime.busy = true;
      } else {
        runtime = null;
        renderStatus({model:"로컬 모델", ready:false, detail:error.message});
      }
    } finally {
      warming = null;
      pending = false;
      render();
    }
  }

  auto.onclick = () => update("auto");
  cpu.onclick = () => update("cpu");
  warm.onclick = () => update("warm");
  cancel.onclick = () => warming?.abort();
  unload.onclick = () => update("unload");
  $("info").addEventListener("close", () => warming?.abort());
  $("model-info").onclick = () => { $("info").showModal(); update(); };
  $("refresh").onclick = () => update();
  return () => update();
})();
