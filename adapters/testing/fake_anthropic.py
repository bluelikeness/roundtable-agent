"""계약 테스트용 가짜 Anthropic API (python -m adapters.testing.fake_anthropic).

Claude 어댑터를 실제 API·키 없이 계약 테스트에 올린다. 어댑터는 env ANTHROPIC_BASE_URL 로 여기에 붙는다.
키는 테스트 전용 값(FAKE_ANTHROPIC_KEY)과 같아야 하고, POST /_fake/auth {"broken": true} 면 모두 401 이다.

마지막 사용자 글의 지시어로 답을 바꾼다.
  [claude:slow]     60초 동안 답하지 않는다
  [claude:buttons]  [버튼: 예약] [버튼: 다른 곳] 이 든 답
  [claude:confirm]  [확정: …] 이 든 답
  그 밖             "echo: <글>"
"""

from __future__ import annotations

import asyncio
import os
import re
import uuid

import uvicorn
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

KEY = os.environ.get("FAKE_ANTHROPIC_KEY", "test-key-not-real")
# 답마다 기다리는 시간(실제 API 처럼). 계약의 큐 깊이 테스트는 답이 0.6초보다 늦어야 질문이 쌓인다
LATENCY_S = float(os.environ.get("FAKE_ANTHROPIC_LATENCY_S", "0"))
DIRECTIVE_RE = re.compile(r"\[claude:(\w+)\]\s*")
state = {"broken": False, "calls": 0}


def _authed(request: Request) -> JSONResponse | None:
    # SDK 는 키 모양에 따라 x-api-key 또는 Authorization: Bearer 로 보낸다
    given = request.headers.get("x-api-key") or request.headers.get("authorization", "").removeprefix("Bearer ")
    if state["broken"] or given != KEY:
        return JSONResponse(
            {"type": "error", "error": {"type": "authentication_error", "message": "invalid x-api-key"}},
            status_code=401,
        )
    return None


def _last_user_text(messages: list[dict]) -> str:
    for m in reversed(messages):
        if m.get("role") != "user":
            continue
        c = m.get("content")
        if isinstance(c, str):
            return c
        return " ".join(b.get("text", "") for b in c if isinstance(b, dict) and b.get("type") == "text")
    return ""


async def messages(request: Request) -> JSONResponse:
    if (denied := _authed(request)) is not None:
        return denied
    body = await request.json()
    state["calls"] += 1
    text = _last_user_text(body.get("messages") or [])
    directives = set(DIRECTIVE_RE.findall(text))
    plain = DIRECTIVE_RE.sub("", text).strip()
    if "slow" in directives:
        await asyncio.sleep(60)
    elif LATENCY_S:
        await asyncio.sleep(LATENCY_S)
    if "buttons" in directives:
        reply = "강남 OO식당 18:30 2명 가능합니다. [버튼: 예약] [버튼: 다른 곳]"
    elif "confirm" in directives:
        reply = "KTX 서울→부산 11/12 07:00 결제 58,800원. 진행할까요? [확정: KTX 서울→부산 11/12 07:00 결제 58,800원]"
    else:
        reply = f"echo: {plain}"
    return JSONResponse(
        {
            "id": f"msg_{uuid.uuid4().hex[:24]}",
            "type": "message",
            "role": "assistant",
            "model": body.get("model", "claude-opus-5-5"),
            "content": [{"type": "text", "text": reply}],
            "stop_reason": "end_turn",
            "stop_sequence": None,
            "usage": {"input_tokens": 10, "output_tokens": 5, "cache_read_input_tokens": 0},
        }
    )


async def model(request: Request) -> JSONResponse:
    if (denied := _authed(request)) is not None:
        return denied
    mid = request.path_params["model_id"]
    return JSONResponse({"id": mid, "type": "model", "display_name": mid, "created_at": "2026-01-01T00:00:00Z"})


async def control_auth(request: Request) -> JSONResponse:
    state["broken"] = bool((await request.json()).get("broken"))
    return JSONResponse({"broken": state["broken"]})


async def control_state(request: Request) -> JSONResponse:
    return JSONResponse(state)


app = Starlette(
    routes=[
        Route("/v1/messages", messages, methods=["POST"]),
        Route("/v1/models/{model_id}", model, methods=["GET"]),
        Route("/_fake/auth", control_auth, methods=["POST"]),
        Route("/_fake/state", control_state, methods=["GET"]),
    ]
)

if __name__ == "__main__":
    uvicorn.run(app, host="0.0.0.0", port=int(os.environ.get("PORT", "8000")), log_level="warning")
