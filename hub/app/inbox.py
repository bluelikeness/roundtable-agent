"""바깥 입구: 다른 AI 비서(피클 등)가 아무 때나 허브의 방에 의견을 넣는다.

POST /api/inbox  Authorization: Bearer <토큰>
  {"room": "방 이름", "text": "의견", "from": "피클"}
받은 글은 그 방의 사용자 메시지로 넣고(앞에 "(피클에서 보낸 의견)"), 오케스트레이터가 평소처럼 실행된다.
토큰(2026-11-28): 봇×기기마다 따로 발급한 토큰(app/inbox_tokens.py, 웹 화면에서 발급·폐기)이면 보낸이 이름은
그 토큰의 이름으로 고정한다(from 무시). 옛 공용 토큰 HUB_INBOX_TOKEN 은 아직 받고, 그때만 from 을 쓴다.
WebSocket 이벤트는 기존 message.ack 이후 흐름 그대로라 05 6장 계약을 바꾸지 않는다.
방은 보관하지 않은 세션의 제목으로 찾는다: 대소문자·공백 무시 일치 → 없으면 유일한 부분 일치.
못 찾으면 404 와 함께 방 이름 목록을 돌려줘 부른 쪽이 사용자에게 되물을 수 있게 한다.

답 돌려주기: POST 는 실행이 끝나기를 최대 inbox_wait_s(기본 15초) 기다린다.
  끝나면 200 {status: done, answer}. 실패면 200 {status: failed|timeout, error}.
  아직이면 202 {status: queued|running, result_url, retry_after_s} — 부른 쪽이 나중에
GET /api/inbox/runs/{run_id} (같은 토큰) 로 다시 받아 간다. 응답 모양은 POST 와 같다.
GET 은 이 입구로 들어온 실행만 보여 준다(다른 방 대화를 토큰으로 읽지 못하게).
"""

import asyncio
import re
import time
import uuid
from collections import deque

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings, get_settings
from app.db import get_db, get_sessionmaker
from app.files import MAX_ATTACHMENTS, serve_file
from app.inbox_files import FetchError, FileIn, fetch_all, run_files
from app.inbox_tokens import inbox_open, sender_for
from app.models import ChatSession, HubFile, Message, MessageRole, Run, RunStatus
from app.runs import SendError

router = APIRouter(prefix="/api")

_recent: deque[float] = deque()

# 입구로 들어온 사용자 메시지 표시. GET 이 이 실행만 보여 주는 데도 쓴다
_PREFIX_RE = re.compile(r"^\([^()\n]{1,40}에서 보낸 의견\) ")
_FINISHED = {RunStatus.done, RunStatus.failed, RunStatus.timeout}


class InboxIn(BaseModel):
    room: str = Field(min_length=1, max_length=200)
    text: str = ""
    sender: str = Field(default="외부", alias="from", max_length=40)
    # 보낼 파일: 파일 주소(URL). 허브가 내려받아 그 메시지의 첨부로 넣는다(inbox_files.py)
    files: list[FileIn] = Field(default_factory=list, max_length=MAX_ATTACHMENTS)


def _norm(s: str | None) -> str:
    return re.sub(r"\s+", "", (s or "")).lower()


async def _check_token(request: Request, settings: Settings, db: AsyncSession) -> str | None:
    """통과하면 고정 보낸이 이름(봇별 토큰) 또는 None(옛 공용 토큰: 본문의 from). 아니면 401/404."""
    if not await inbox_open(db, settings):
        # 입구를 켜지 않았으면 있는지도 알리지 않는다
        raise HTTPException(404, "not_found")
    auth = request.headers.get("authorization", "")
    given = auth[7:].strip() if auth.lower().startswith("bearer ") else ""
    ok, sender = await sender_for(db, given, settings) if given else (False, None)
    if not ok:
        raise HTTPException(401, "unauthorized")
    return sender


def _rate_ok(limit: int) -> bool:
    now = time.monotonic()
    while _recent and now - _recent[0] > 60:
        _recent.popleft()
    if len(_recent) >= limit:
        return False
    _recent.append(now)
    return True


async def _find_room(
    db: AsyncSession, room: str
) -> tuple[ChatSession | None, list[str]]:
    rows = (
        (
            await db.execute(
                select(ChatSession)
                .where(ChatSession.archived.is_(False), ChatSession.trashed_at.is_(None))
                .order_by(ChatSession.last_message_at.desc().nulls_last())
            )
        )
        .scalars()
        .all()
    )
    want = _norm(room)
    exact = [s for s in rows if _norm(s.title) == want]
    if len(exact) >= 1:
        return exact[0], []
    part = [s for s in rows if want and want in _norm(s.title)]
    if len(part) == 1:
        return part[0], []
    names = [s.title for s in (part or rows) if s.title][:20]
    return None, names


def _result_url(run_id: uuid.UUID) -> str:
    return f"/api/inbox/runs/{run_id}"


async def _result(run_id: uuid.UUID) -> dict | None:
    """실행 상태와(끝났으면) 정리 답. 입구로 들어온 실행이 아니면 None."""
    async with get_sessionmaker()() as db:
        run = await db.get(Run, run_id)
        if run is None or run.user_message_id is None:
            return None
        um = await db.get(Message, run.user_message_id)
        if um is None or not _PREFIX_RE.match(um.raw):
            return None
        session = await db.get(ChatSession, run.session_id)
        out: dict = {
            "room": session.title if session else None,
            "session_id": str(run.session_id),
            "run_id": str(run.id),
            "status": run.status.value,
        }
        if run.status not in _FINISHED:
            return out
        if run.status != RunStatus.done:
            out["error"] = run.error or run.status.value
            return out
        # 정리 답은 run 과 직접 이어져 있지 않다: 이 실행의 사용자 메시지 다음, 다음 사용자 메시지 전의
        # 마지막 final. 세션 안의 실행은 차례로 돌므로 그 사이가 이 실행의 몫이다
        nxt = (
            await db.execute(
                select(Message.seq)
                .where(
                    Message.session_id == run.session_id,
                    Message.role == MessageRole.user,
                    Message.seq > um.seq,
                )
                .order_by(Message.seq)
                .limit(1)
            )
        ).scalar()
        q = select(Message).where(
            Message.session_id == run.session_id,
            Message.role == MessageRole.claude,
            Message.seq > um.seq,
        )
        if nxt is not None:
            q = q.where(Message.seq < nxt)
        msgs = (await db.execute(q.order_by(Message.seq))).scalars().all()
        finals = [m for m in msgs if (m.structured or {}).get("kind") == "final"]
        out["answer"] = finals[-1].raw if finals else ""
        # 그 실행에서 봇들이 만든 파일. 있을 때만 싣고, 같은 토큰으로 받아 갈 주소를 붙인다
        files = await run_files(db, run.session_id, um.seq, nxt)
        if files:
            out["files"] = [{**f, "url": f"{_result_url(run.id)}/files/{f['id']}"} for f in files]
        return out


def _reply(res: dict, wait_s: float) -> JSONResponse:
    if res["status"] in {s.value for s in _FINISHED}:
        return JSONResponse(res, status_code=200)
    retry = max(5, int(wait_s))
    res = {
        **res,
        "result_url": _result_url(uuid.UUID(res["run_id"])),
        "retry_after_s": retry,
        "message": f"아직 진행 중입니다. {retry}초쯤 뒤 result_url 을 같은 토큰으로 GET 해서 답을 받아 가세요.",
    }
    return JSONResponse(res, status_code=202, headers={"Retry-After": str(retry)})


@router.post("/inbox")
async def inbox(
    body: InboxIn,
    request: Request,
    db: AsyncSession = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> JSONResponse:
    fixed = await _check_token(request, settings, db)
    text = body.text.strip()
    if not text and not body.files:
        raise HTTPException(422, "empty_text")
    if len(text) > settings.inbox_max_chars:
        raise HTTPException(413, "text_too_long")
    if not _rate_ok(settings.inbox_per_minute):
        raise HTTPException(429, "too_many_requests")
    session, names = await _find_room(db, body.room)
    if session is None:
        return JSONResponse(
            {"detail": "room_not_found", "rooms": names}, status_code=404
        )
    sender = fixed or body.sender.strip() or "외부"
    try:
        file_ids = await fetch_all(db, settings, body.files, sender)
    except FetchError as e:
        return JSONResponse({"detail": "file_fetch_failed", "url": e.url, "reason": e.reason}, status_code=422)
    manager = request.app.state.run_manager
    try:
        ack = await manager.send(session.id, f"({sender}에서 보낸 의견) {text}", None, file_ids or None)
    except SendError as e:
        raise HTTPException(409, e.code) from None
    run_id = ack.payload.run_id
    deadline = time.monotonic() + settings.inbox_wait_s
    res = await _result(run_id)
    while (
        res is not None
        and res["status"] not in {s.value for s in _FINISHED}
        and time.monotonic() < deadline
    ):
        await asyncio.sleep(0.5)
        res = await _result(run_id)
    if res is None:  # 방금 넣은 실행이라 없을 수 없다
        raise HTTPException(500, "run_missing")
    return _reply(res, settings.inbox_wait_s)


@router.get("/inbox/runs/{run_id}/files/{file_id}")
async def inbox_file(
    run_id: uuid.UUID,
    file_id: str,
    request: Request,
    db: AsyncSession = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> FileResponse:
    """답에 실린 파일 받기. 입구로 들어온 실행이고, 그 실행의 답에 실린 파일만 준다."""
    await _check_token(request, settings, db)
    res = await _result(run_id)
    if res is None or file_id not in {f["id"] for f in res.get("files") or []}:
        raise HTTPException(404, "file_not_found")
    row = await db.get(HubFile, file_id)
    if row is None:
        raise HTTPException(404, "file_not_found")
    return serve_file(settings, row)


@router.get("/inbox/runs/{run_id}")
async def inbox_result(
    run_id: uuid.UUID,
    request: Request,
    db: AsyncSession = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> JSONResponse:
    await _check_token(request, settings, db)
    res = await _result(run_id)
    if res is None:
        raise HTTPException(404, "run_not_found")
    return _reply(res, settings.inbox_wait_s)
