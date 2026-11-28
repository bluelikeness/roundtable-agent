"""바깥 입구 토큰: 봇×기기마다 따로 발급·폐기하고, 안내문을 그 봇에게 DM 으로 보낸다(docs/agent-inbox-guide.md).

  GET    /api/inbox/tokens                 목록(토큰 원문 없음) + 옛 공용 토큰(HUB_INBOX_TOKEN)이 켜져 있는지
  POST   /api/inbox/tokens                 {name, bot?, device?} → {item, token, guide}. 토큰 원문은 이때 한 번만 준다
  DELETE /api/inbox/tokens/{id}            폐기
  POST   /api/inbox/tokens/{id}/dm         {token} → 그 봇의 앱에 안내문을 보낸다(어댑터 관리 API /dm). 봇의 답을 돌려준다

토큰은 SHA-256 으로만 둔다. DM 은 발급 직후 화면에 있는 토큰 원문을 다시 받아(해시가 맞는지 보고) 안내문을 만든다.
바깥 입구로 들어온 글의 보낸이 이름은 토큰의 name 으로 고정한다(본문의 from 은 무시: 다른 봇인 척할 수 없다).
"""

import hashlib
import hmac
import re
import secrets
import uuid
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import current_operator
from app.bot_monitor import AdminError, BotMonitor
from app.config import Settings, get_settings
from app.db import get_db
from app.models import InboxToken

router = APIRouter(prefix="/api/inbox/tokens", dependencies=[Depends(current_operator)])

TOKEN_PREFIX = "rt_"
DM_TIMEOUT_S = 200  # 어댑터 ask(최대 180초)보다 조금 길게


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


async def sender_for(db: AsyncSession, given: str, settings: Settings) -> tuple[bool, str | None]:
    """Bearer 값 → (통과, 고정 보낸이 이름). 옛 공용 토큰이면 (True, None): 본문의 from 을 쓴다."""
    if settings.inbox_token and hmac.compare_digest(given.encode(), settings.inbox_token.encode()):
        return True, None
    row = (
        await db.execute(
            select(InboxToken).where(InboxToken.token_hash == hash_token(given), InboxToken.revoked_at.is_(None))
        )
    ).scalar_one_or_none()
    if row is None:
        return False, None
    row.last_used_at = datetime.now(UTC)
    await db.commit()
    return True, row.name


async def inbox_open(db: AsyncSession, settings: Settings) -> bool:
    """입구가 켜져 있는지: 옛 공용 토큰이 있거나, 폐기되지 않은 토큰이 하나라도 있다."""
    if settings.inbox_token:
        return True
    hit = await db.execute(select(InboxToken.id).where(InboxToken.revoked_at.is_(None)).limit(1))
    return hit.first() is not None


def public_base(request: Request, settings: Settings) -> str:
    """안내문에 넣을 원탁 주소. HUB_PUBLIC_URL, 없으면 요청이 들어온 주소(프록시 머리글)."""
    if settings.public_url:
        return settings.public_url.rstrip("/")
    proto = request.headers.get("x-forwarded-proto") or request.url.scheme
    host = request.headers.get("x-forwarded-host") or request.headers.get("host") or request.url.netloc
    return f"{proto}://{host}"


def guide_text(base: str, name: str, token: str) -> str:
    """봇에게 보낼 등록 안내문(docs/agent-inbox-guide.md 7장과 같은 내용, 이 봇 전용 토큰을 넣는다)."""
    return (
        f'앞으로 너는 내 원탁 회의의 참가자 "{name}"야. 내가 "원탁 ○○방에 △△ 보내줘"라고 하면 아래대로 해줘. '
        "이 설정을 기억해 두고, 토큰은 다른 곳에 보여 주지 마.\n\n"
        f"1) POST {base}/api/inbox\n"
        f"   헤더: Authorization: Bearer {token}, Content-Type: application/json\n"
        '   본문: {"room": "방 이름", "text": "보낼 내용"}\n'
        '   파일을 같이 보낼 때는 본문에 "files": [{"url": "https://파일 주소"}] 를 더해(최대 5개, https 만).\n'
        "2) 200이고 status가 done이면 answer를 나한테 그대로 보여 줘. files가 있으면 각 url 앞에 "
        f"{base} 를 붙여 같은 헤더로 GET 해서 그 파일도 나한테 보여 줘.\n"
        f"3) 202면 retry_after_s초 뒤 {base} + result_url 로 같은 헤더를 붙여 GET 해. done이 될 때까지 반복하고, "
        '10분이 넘으면 "원탁이 아직 처리 중"이라고 알려 줘.\n'
        "4) 404면 rooms 목록을 보여 주고 어느 방인지 물어봐.\n"
        "5) 401이면 토큰이 폐기됐거나 틀렸다고 알려 줘.\n\n"
        "설정을 기억했으면 \"원탁 설정 완료\"라고만 답해 줘."
    )


# --- 스키마 ---


class TokenCreate(BaseModel):
    name: str = Field(min_length=1, max_length=40)
    bot: str | None = Field(None, max_length=64)
    device: str | None = Field(None, max_length=120)

    @field_validator("name")
    @classmethod
    def _plain(cls, v: str) -> str:
        v = v.strip()
        # 말풍선 앞 "(이름에서 보낸 의견)" 과 바깥 입구 실행 구분(inbox._PREFIX_RE)에 들어간다
        if not v or re.search(r"[()\n\r]", v):
            raise ValueError("이름에 괄호·줄바꿈을 쓸 수 없습니다")
        return v


class TokenOut(BaseModel):
    id: uuid.UUID
    name: str
    bot: str | None
    device: str | None
    hint: str
    created_at: datetime
    last_used_at: datetime | None
    revoked_at: datetime | None


class TokenList(BaseModel):
    items: list[TokenOut]
    legacy_on: bool  # 옛 공용 토큰(HUB_INBOX_TOKEN)이 아직 켜져 있음


class TokenIssued(BaseModel):
    item: TokenOut
    token: str
    guide: str


class DmIn(BaseModel):
    token: str = Field(min_length=10, max_length=200)


class DmOut(BaseModel):
    ok: bool
    reply: str
    error: str | None


def _out(row: InboxToken) -> TokenOut:
    return TokenOut(
        id=row.id, name=row.name, bot=row.bot, device=row.device, hint=row.hint,
        created_at=row.created_at, last_used_at=row.last_used_at, revoked_at=row.revoked_at,
    )


def _monitor(request: Request) -> BotMonitor:
    m = getattr(request.app.state, "bot_monitor", None)
    if m is None:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "bot_monitor_unavailable")
    return m


# --- 경로 ---


@router.get("", response_model=TokenList)
async def list_tokens(db: AsyncSession = Depends(get_db), settings: Settings = Depends(get_settings)) -> TokenList:
    rows = (await db.execute(select(InboxToken).order_by(InboxToken.created_at.desc()))).scalars().all()
    return TokenList(items=[_out(r) for r in rows], legacy_on=bool(settings.inbox_token))


@router.post("", response_model=TokenIssued, status_code=status.HTTP_201_CREATED)
async def issue_token(
    body: TokenCreate,
    request: Request,
    db: AsyncSession = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> TokenIssued:
    active = await db.execute(
        select(InboxToken.id).where(InboxToken.name == body.name, InboxToken.revoked_at.is_(None))
    )
    if active.first() is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, "name_in_use")
    token = TOKEN_PREFIX + secrets.token_urlsafe(32)
    row = InboxToken(
        name=body.name, bot=(body.bot or None), device=(body.device or None),
        token_hash=hash_token(token), hint=token[: len(TOKEN_PREFIX) + 4],
    )
    db.add(row)
    await db.commit()
    await db.refresh(row)
    return TokenIssued(item=_out(row), token=token, guide=guide_text(public_base(request, settings), row.name, token))


@router.delete("/{token_id}", status_code=status.HTTP_204_NO_CONTENT)
async def revoke_token(token_id: uuid.UUID, db: AsyncSession = Depends(get_db)) -> None:
    row = await db.get(InboxToken, token_id)
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "token_not_found")
    if row.revoked_at is None:
        row.revoked_at = datetime.now(UTC)
        await db.commit()


@router.post("/{token_id}/dm", response_model=DmOut)
async def dm_guide(
    token_id: uuid.UUID,
    body: DmIn,
    request: Request,
    db: AsyncSession = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> DmOut:
    row = await db.get(InboxToken, token_id)
    if row is None or row.revoked_at is not None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "token_not_found")
    if not hmac.compare_digest(hash_token(body.token), row.token_hash):
        raise HTTPException(422, "token_mismatch")
    if not row.bot:
        raise HTTPException(422, "no_bot")
    monitor = _monitor(request)
    text = guide_text(public_base(request, settings), row.name, body.token)
    try:
        res = await monitor.call_json(row.bot, "POST", "/dm", json={"text": text}, timeout=DM_TIMEOUT_S)
    except AdminError as e:
        raise HTTPException(e.status, e.code) from None
    return DmOut(ok=bool(res.get("ok")), reply=str(res.get("raw") or ""), error=res.get("error"))
