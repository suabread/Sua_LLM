"""Text-only SSE clients for the three supported hosted providers."""

import json
from urllib.parse import quote

import httpx

from .engine import ModelError


MAX_TOKENS = 4096
_BLOCKED = "API 제공사가 이 요청의 응답을 제한했습니다."
_INCOMPLETE = "외부 모델의 응답이 완료되기 전에 중단되었습니다."
_FAILED = "API 제공사가 요청을 처리하지 못했습니다. 잠시 후 다시 시도해 주세요."


def _request(provider, model, key, messages):
    # Do not serialize the original chat objects (e.g. attached source excerpts).
    turns = []
    for message in messages:
        role, text = message["role"], message["content"]
        if role not in ("user", "assistant") or not isinstance(text, str):
            raise ModelError("외부 모델에 보낼 대화 형식을 확인해 주세요.")
        turns.append({"role": role, "content": text})
    if provider == "openai":
        return ("https://api.openai.com/v1/responses", {"Authorization": "Bearer " + key},
                {"model": model, "input": turns, "max_output_tokens": MAX_TOKENS, "store": False, "stream": True})
    if provider == "anthropic":
        return ("https://api.anthropic.com/v1/messages", {"x-api-key": key, "anthropic-version": "2026-10-21"},
                {"model": model, "messages": turns, "max_tokens": MAX_TOKENS, "stream": True})
    if provider == "gemini":
        url = ("https://generativelanguage.googleapis.com/v1beta/models/"
               + quote(model, safe="") + ":streamGenerateContent?alt=sse")
        contents = [{"role": "model" if m["role"] == "assistant" else "user",
                     "parts": [{"text": m["content"]}]} for m in turns]
        return url, {"x-goog-api-key": key}, {
            "contents": contents, "generationConfig": {"maxOutputTokens": MAX_TOKENS},
        }
    raise ModelError("지원하지 않는 API 제공사입니다.")


def _check_status(status):
    # Error bodies can echo submitted text and even credentials.
    if status in (401, 403):
        raise ModelError("API 키와 해당 모델의 사용 권한을 확인해 주세요.")
    if status in (402, 429):
        raise ModelError("API 요청 한도나 결제 상태를 확인해 주세요.")
    if status in (400, 404, 413, 422):
        raise ModelError("API 모델 이름과 입력 길이, 요청 형식을 확인해 주세요.")
    if not 200 <= status < 300:
        raise ModelError(_FAILED)


async def _events(response):
    """Dispatch complete SSE records only, ignoring comments and keep-alives."""
    data = []
    async for line in response.aiter_lines():
        if line.startswith("data:"):
            data.append(line[5:].removeprefix(" "))
        elif not line and data:
            payload = "\n".join(data)
            data.clear()
            if payload == "[DONE]":
                break  # A transport sentinel alone does not establish completion.
            event = json.loads(payload)
            if event.get("error") or event.get("type") in ("error", "response.failed"):
                raise ModelError(_FAILED)
            yield event


def _gemini(event):
    if event.get("promptFeedback", {}).get("blockReason"):
        raise ModelError(_BLOCKED)
    candidates = event.get("candidates")
    if not candidates:
        return "", None
    candidate = candidates[0]
    reason = candidate.get("finishReason")
    if reason in ("SAFETY", "BLOCKLIST", "PROHIBITED_CONTENT", "SPII", "RECITATION", "IMAGE_SAFETY"):
        raise ModelError(_BLOCKED)
    if reason not in (None, "STOP", "MAX_TOKENS", "FINISH_REASON_UNSPECIFIED"):
        raise ModelError(_INCOMPLETE)
    parts = candidate.get("content", {}).get("parts", [])
    return "".join(part.get("text", "") for part in parts if not part.get("thought")), reason


async def _answer(provider, response):
    received = limited = False
    async for event in _events(response):
        kind = event.get("type")
        text, done = "", False
        if provider == "openai":
            if kind in ("response.output_text.delta", "response.refusal.delta"):
                text = event["delta"]
            elif kind == "response.completed":
                done = True
            elif kind == "response.incomplete":
                reason = (event["response"].get("incomplete_details") or {}).get("reason")
                if reason != "max_output_tokens":
                    raise ModelError(_BLOCKED if reason == "content_filter" else _INCOMPLETE)
                limited = done = True
        elif provider == "gemini":
            text, reason = _gemini(event)
            limited = reason == "MAX_TOKENS"
            done = limited or reason == "STOP"
        else:  # Anthropic reports the stop reason before message_stop.
            if kind == "content_block_delta" and event["delta"]["type"] == "text_delta":
                text = event["delta"]["text"]
            elif kind == "message_delta":
                reason = event["delta"].get("stop_reason")
                if reason == "refusal":
                    raise ModelError(_BLOCKED)
                if reason not in (None, "end_turn", "stop_sequence", "max_tokens"):
                    raise ModelError(_INCOMPLETE)
                if reason == "max_tokens":
                    limited = True
            elif kind == "message_stop":
                done = True
        if not isinstance(text, str) or "\x00" in text:
            raise ModelError("외부 API에서 잘못된 텍스트를 받았습니다.")
        if text:
            text.encode("utf-8")  # Reject unpaired surrogates before streaming or saving.
            received = received or bool(text.strip())
            yield text
        if done:
            if not received:
                raise ModelError("외부 모델이 답변을 반환하지 않았습니다. 질문을 줄여 다시 시도해 주세요.")
            if limited:
                yield "\n\n[답변 길이 제한에 도달했습니다. 이어서 질문해 주세요.]"
            return
    raise ModelError(_INCOMPLETE)


async def stream_cloud(provider: str, model: str, key: str, messages: list[dict]):
    """Send one approved request. Never retry, redirect, or fall back to another provider."""
    url, headers, payload = _request(provider, model, key, messages)
    timeout = httpx.Timeout(120, connect=10)
    try:
        async with httpx.AsyncClient(timeout=timeout, trust_env=False, follow_redirects=False) as client:
            async with client.stream("POST", url, headers=headers, json=payload) as response:
                _check_status(response.status_code)
                async for text in _answer(provider, response):
                    yield text
    except httpx.TimeoutException:
        raise ModelError("외부 API 응답 대기 시간이 초과되었습니다.") from None
    except httpx.HTTPError:
        raise ModelError("외부 API에 연결할 수 없습니다. 네트워크 상태를 확인해 주세요.") from None
    except (ValueError, KeyError, TypeError, AttributeError, IndexError):
        raise ModelError("외부 API 응답 형식을 확인할 수 없습니다.") from None
