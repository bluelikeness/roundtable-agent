"""늦은 답: 어댑터가 시간 초과로 끝난 ask 의 답을 나중에 받아 그 방에 넣는다.

POST /internal/followup  X-Hub-Token(어댑터 토큰)
  {"bot": "pickle", "thread_id": "<세션 id>", "text": "봇 답", "files": ["f_…"]}
받은 답은 그 방의 사용자 메시지 "[늦은 답: <봇>] …" 로 넣고(봇이 만든 파일은 첨부로) 오케스트레이터가 평소처럼
실행된다. orchestrator.md "늦은 답" 절이 이 표시를 보고 멈췄던 다음 단계를 잇는다.
WebSocket 이벤트는 기존 message.ack 이후 흐름 그대로라 05 6장 계약을 바꾸지 않는다(바깥 입구와 같음).
thread_id 는 세션 id 다(orchestrator.md 호출 규칙). 봇 메뉴 DM(thread_id=hub-dm)의 늦은 답은 방 대신 그 봇의
DM 기록에 late 로 남긴다(bot_dm.py). 웹(nginx)은 /internal 을 프록시하지 않는다.
"""

import hmac
import re
import uuid

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from pydantic import BaseModel, Field

from app.bot_dm import DM_THREAD, add_line, file_meta
from app.config import Settings, get_settings
from app.files import MAX_ATTACHMENTS
from app.runs import SendError

router = APIRouter(prefix="/internal")

TEXT_MAX = 4000


class FollowupIn(BaseModel):
    bot: str = Field(min_length=1, max_length=64)
    thread_id: str = Field(min_length=1, max_length=64)
    text: str = Field(default="", max_length=20000)
    files: list[str] = Field(default_factory=list, max_length=MAX_ATTACHMENTS)


def marker(bot: str) -> str:
    return f"[늦은 답: {bot}]"


@router.post("/followup")
async def followup(
    body: FollowupIn,
    request: Request,
    x_hub_token: str = Header(""),
    settings: Settings = Depends(get_settings),
) -> dict:
    token = settings.read_adapter_token()
    if not token or not hmac.compare_digest(x_hub_token.encode(), token.encode()):
        raise HTTPException(401, "bad_token")
    bot = re.sub(r"[^A-Za-z0-9_-]", "", body.bot)[:64] or "bot"
    text = body.text.strip()
    if len(text) > TEXT_MAX:
        text = text[:TEXT_MAX] + "…(뒤는 잘림)"
    if not text and not body.files:
        raise HTTPException(422, "empty")
    if body.thread_id == DM_THREAD:
        line = await add_line(bot, "late", text, await file_meta(body.files))
        return {"dm_id": line}
    try:
        sid = uuid.UUID(body.thread_id)
    except ValueError:
        raise HTTPException(404, "session_not_found") from None
    manager = request.app.state.run_manager
    try:
        ack = await manager.send(sid, f"{marker(bot)} {text}".rstrip(), None, body.files)
    except SendError as e:
        code = 404 if e.code in {"session_not_found", "session_trashed", "file_not_found"} else 409
        raise HTTPException(code, e.code) from None
    return {"run_id": str(ack.payload.run_id), "session_id": str(sid)}
