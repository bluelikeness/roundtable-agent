"""봇 메뉴 "DM 보내기": 방을 만들지 않고 그 봇에게만 글을 보내고, 주고받은 글을 남긴다(docs/05-ui.md 4장).

  GET  /api/bots/{bot}/dm?after=<id>   주고받은 글(최근 DM_KEEP 개, after 뒤만) + 지금 답을 기다리는 중인지
  POST /api/bots/{bot}/dm  {text}      내 글을 남기고 곧바로 돌려준다(202). 보내기·답 기다리기는 배경에서 하고,
                                       답(또는 실패)은 같은 기록에 남는다. 창을 닫아도 답은 잃지 않는다

보내는 길은 어댑터 관리 API POST /dm(평소 ask 와 같은 길, 대화 이름 hub-dm, 최대 180초). 시간 안에 안 끝난 답은
어댑터의 늦은 답(/internal/followup, thread_id=hub-dm)으로 와서 role=late 로 남는다(followup.py).
WebSocket 이벤트는 쓰지 않는다(05 6장 계약 그대로). 웹은 창이 열려 있는 동안 GET 으로 새 글을 읽는다.
"""

import asyncio
import logging
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import current_operator
from app.bot_monitor import AdminError, BotMonitor
from app.db import get_db, get_sessionmaker
from app.files import file_out
from app.models import BotDm, HubFile

log = logging.getLogger("hub.bot_dm")

router = APIRouter(prefix="/api/bots", dependencies=[Depends(current_operator)])

DM_THREAD = "hub-dm"  # 어댑터 관리 API /dm 이 쓰는 대화 이름(adapters/admin_api.py)
DM_TIMEOUT_S = 200  # 어댑터 /dm 의 ask(최대 180초)보다 조금 길게
DM_KEEP = 100  # 창에 보여 줄 최근 글 수
TEXT_MAX = 4000

# 답을 기다리는 중인 봇과 그 작업(프로세스가 끝나면 사라진다. 그때 기다리던 답은 늦은 답으로만 온다)
_pending: dict[str, asyncio.Task] = {}

_ERRORS = {
    "timeout": "시간 안에 답이 끝나지 않았습니다. 봇이 계속 쓰고 있으면 끝난 뒤 늦은 답으로 여기에 들어옵니다",
    "unavailable": "지금 이 봇을 쓸 수 없습니다(폰 연결·잠금 확인)",
    "login_required": "봇 앱 로그인이 필요합니다",
    "rate_limited": "잠시 뒤 다시 보내세요(보내는 간격 제한)",
    "adapter_unreachable": "어댑터에 닿지 않습니다",
}


class DmIn(BaseModel):
    text: str = Field(min_length=1, max_length=TEXT_MAX)


class DmLine(BaseModel):
    id: int
    role: str
    text: str
    files: list[dict[str, Any]] = []
    created_at: str


class DmList(BaseModel):
    items: list[DmLine]
    pending: bool


def _line(r: BotDm) -> DmLine:
    return DmLine(id=r.id, role=r.role, text=r.text, files=r.files or [], created_at=r.created_at.isoformat())


def _monitor(request: Request) -> BotMonitor:
    m = getattr(request.app.state, "bot_monitor", None)
    if m is None:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "bot_monitor_unavailable")
    return m


async def add_line(bot: str, role: str, text: str, files: list[dict[str, Any]] | None = None) -> int:
    async with get_sessionmaker()() as db:
        row = BotDm(bot=bot, role=role, text=text, files=files or None)
        db.add(row)
        await db.commit()
        return row.id


async def file_meta(ids: list[str]) -> list[dict[str, Any]]:
    """허브 파일 id 들의 메타(id·name·mime·size). 없는 id 는 뺀다."""
    if not ids:
        return []
    async with get_sessionmaker()() as db:
        rows = (await db.execute(select(HubFile).where(HubFile.id.in_(ids)))).scalars().all()
    by = {r.id: r for r in rows}
    return [{k: file_out(by[i])[k] for k in ("id", "name", "mime", "size")} for i in ids if i in by]


async def _deliver(monitor: BotMonitor, bot: str, text: str) -> None:
    try:
        res = await monitor.call_json(bot, "POST", "/dm", json={"text": text}, timeout=DM_TIMEOUT_S)
        if not isinstance(res, dict):
            raise AdminError(502, "adapter_bad_response")
        if res.get("ok"):
            files = [
                {k: f.get(k) for k in ("id", "name", "mime", "size")}
                for f in ((res.get("structured") or {}).get("files") or [])
                if isinstance(f, dict) and f.get("id")
            ]
            await add_line(bot, "bot", str(res.get("raw") or ""), files)
        else:
            code = str(res.get("error") or "")
            await add_line(bot, "err", _ERRORS.get(code, f"보내지 못함: {code or '알 수 없음'}"))
    except AdminError as e:
        await add_line(bot, "err", _ERRORS.get(e.code, f"보내지 못함: {e.code}"))
    except Exception:  # noqa: BLE001 - 배경 작업이 죽어도 기록은 남긴다
        log.exception("DM 보내기 오류: %s", bot)
        await add_line(bot, "err", "보내지 못함: 허브 오류")
    finally:
        _pending.pop(bot, None)


@router.get("/{bot}/dm", response_model=DmList)
async def list_dm(
    bot: str, after: int = Query(0, ge=0), db: AsyncSession = Depends(get_db)
) -> DmList:
    q = select(BotDm).where(BotDm.bot == bot, BotDm.id > after).order_by(BotDm.id.desc()).limit(DM_KEEP)
    rows = list(reversed((await db.execute(q)).scalars().all()))
    return DmList(items=[_line(r) for r in rows], pending=bot in _pending)


@router.post("/{bot}/dm", response_model=DmList, status_code=status.HTTP_202_ACCEPTED)
async def send_dm(bot: str, body: DmIn, request: Request) -> DmList:
    text = body.text.strip()
    if not text:
        raise HTTPException(422, "empty_text")
    monitor = _monitor(request)
    try:
        monitor.bot(bot)  # 없는 봇·관리 주소 없는 봇은 바로 404
    except AdminError as e:
        raise HTTPException(e.status, e.code) from None
    if bot in _pending:
        raise HTTPException(status.HTTP_409_CONFLICT, "dm_pending")
    me = await add_line(bot, "me", text)
    _pending[bot] = asyncio.get_running_loop().create_task(_deliver(monitor, bot, text), name=f"dm:{bot}")
    async with get_sessionmaker()() as db:
        row = await db.get(BotDm, me)
    return DmList(items=[_line(row)], pending=True)
