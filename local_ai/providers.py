"""Local selection of remote text models. Never put credentials in the chat store."""

import asyncio
import os
import re
import secrets
from time import monotonic
from typing import Literal

from fastapi import APIRouter, Header, HTTPException
from pydantic import BaseModel, ConfigDict, Field, SecretStr, StrictBool


Provider = Literal["openai", "gemini", "anthropic"]
PROVIDERS = {
    "openai": ("GPT", "gpt-6.3-astra", "OPENAI_API_KEY"),
    "gemini": ("Gemini", "gemini-3.8-flash", "GEMINI_API_KEY"),
    "anthropic": ("Claude", "claude-sonnet-5-6", "ANTHROPIC_API_KEY"),
}
SESSION_TTL = 3600


def take_environment_keys():
    # Called only at server startup. Do not pass API keys to any launched apps.
    values = {p: os.environ.pop(env, "").strip() for p, (_, _, env) in PROVIDERS.items()}
    google = os.environ.pop("GOOGLE_API_KEY", "").strip()
    values["gemini"] = values["gemini"] or google
    return {p: key for p, key in values.items() if key}


class Connect(BaseModel):
    model_config = ConfigDict(extra="forbid")
    provider: Provider
    key: SecretStr = Field(min_length=1, max_length=1024)


class Remote(BaseModel):
    model_config = ConfigDict(extra="forbid")
    provider: Provider
    model: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9._-]{1,95}$")
    session: SecretStr | None = Field(default=None, max_length=100)
    confirmed: StrictBool
    # Set only when the user opted in to continuing an external conversation.
    history_length: int | None = Field(default=None, ge=0, strict=True)

    @property
    def tag(self):
        return self.provider + ":" + self.model

    def messages(self, question, history):
        turns = []
        if self.history_length is not None:
            if self.history_length != len(history):
                raise HTTPException(409, "다른 탭에서 대화가 변경됐어요. 다시 열어 확인해 주세요.")
            turns = previous_turns(history, self.tag)
        return [*turns, {"role": "user", "content": question}]


def previous_turns(history, tag):
    """Use the same selection for the local preview and the outgoing request."""
    if not tag or tag.partition(":")[0] not in PROVIDERS:
        return []
    remaining = 24000
    turns = []
    for i in range(len(history), max(1, len(history) - 12), -2):
        user, answer = history[i-2:i]
        if user["role"] != "user" or answer["role"] != "assistant" or answer.get("model_tag") != tag:
            break
        remaining -= len(user["content"]) + len(answer["content"])
        if remaining < 0:
            break
        turns[:0] = [{"role": m["role"], "content": m["content"]} for m in (user, answer)]
    return turns


def _checked_key(key):
    if not re.fullmatch(r"[!-~]{8,1024}", key):
        raise HTTPException(422, "API 키의 길이와 공백을 확인해 주세요.")
    return key


class Providers:
    def __init__(self, environment=None):
        self.environment = environment or {}
        self.sessions = {}

    def _expire(self):
        now = monotonic()
        for token, (_, _, expiry) in list(self.sessions.items()):
            if expiry <= now:
                del self.sessions[token]

    def _remove_idle(self, token):
        # Release the key even when the browser is closed and no further API
        # requests arrive. Only a token, never the key, is held by the timer.
        if session := self.sessions.get(token):
            remaining = session[2] - monotonic()
            if remaining <= 0:
                del self.sessions[token]
            else:
                asyncio.get_running_loop().call_later(remaining, self._remove_idle, token)

    def authorize(self, remote):
        if not remote.confirmed:
            raise HTTPException(403, "외부 전송 내용을 먼저 확인해 주세요.")
        if not remote.model.startswith({"openai": ("gpt-", "o1", "o3", "o4"),
                                        "gemini": "gemini-", "anthropic": "claude-"}[remote.provider]):
            raise HTTPException(422, "제공사와 모델 ID가 맞는지 확인해 주세요.")
        if remote.session is not None:
            self._expire()
            token = remote.session.get_secret_value()
            session = self.sessions.get(token)
            if not session or session[0] != remote.provider:
                raise HTTPException(401, "키 연결이 만료됐어요. 모델 설정에서 다시 연결해 주세요.")
            self.sessions[token] = (*session[:2], monotonic() + SESSION_TTL)
            return session[1]
        if key := self.environment.get(remote.provider):
            return _checked_key(key)
        raise HTTPException(401, "선택한 제공사의 API 키를 먼저 연결해 주세요.")

    def router(self, engine):
        router = APIRouter(prefix="/api")

        @router.get("/models")
        async def catalog():
            self._expire()
            return dict(local=engine.name, ready=engine.ready, deep=getattr(engine, "deep_ready", False),
                        context=engine.context,
                        providers=[dict(id=p, label=label, model=model, variable=env,
                                        configured=p in self.environment)
                                   for p, (label, model, env) in PROVIDERS.items()])

        @router.post("/model-sessions")
        async def connect(item: Connect):
            key = _checked_key(item.key.get_secret_value().strip())
            self._expire()
            if len(self.sessions) >= 48:
                raise HTTPException(429, "임시 연결이 많아요. 사용하지 않는 연결을 해제해 주세요.")
            token = secrets.token_urlsafe(32)
            self.sessions[token] = (item.provider, key, monotonic() + SESSION_TTL)
            asyncio.get_running_loop().call_later(SESSION_TTL, self._remove_idle, token)
            return {"session": token}

        @router.delete("/model-sessions")
        async def forget(x_sua_session: str = Header(max_length=100)):
            self.sessions.pop(x_sua_session, None)

        return router
