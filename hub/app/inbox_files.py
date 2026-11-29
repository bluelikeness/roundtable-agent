"""바깥 입구의 파일: 보낼 때는 파일 주소(URL)를 받아 허브가 내려받아 보관함에 넣고, 답에는 그 실행에서 봇들이 만든
파일을 같은 토큰으로 받아 갈 주소와 함께 싣는다(docs/agent-inbox-guide.md).

내려받기 안전장치(바깥이 시키는 요청이라 서버를 거쳐 내부망을 엿보지 못하게):
- https 만. 주소의 호스트가 가리키는 IP 가 모두 공인 주소여야 한다(사설·루프백·링크로컬·예약 대역 거절)
- 넘겨주기(redirect)는 직접 따라가며 매번 같은 검사를 한다(최대 3번)
- 크기는 파일 보관함 상한(file_max_mb), 시간은 FETCH_TIMEOUT_S
"""

import asyncio
import ipaddress
import logging
import re
import socket
from typing import Any
from urllib.parse import unquote, urljoin, urlsplit

import httpx
from fastapi import HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings
from app.files import store_stream
from app.models import Message, MessageRole

log = logging.getLogger("hub.inbox_files")

FETCH_TIMEOUT_S = 60.0
MAX_REDIRECTS = 3


class FileIn(BaseModel):
    url: str = Field(min_length=9, max_length=2000)
    name: str | None = Field(None, max_length=200)


class FetchError(Exception):
    def __init__(self, url: str, reason: str):
        super().__init__(reason)
        self.url = url
        self.reason = reason


async def _check_url(url: str) -> None:
    parts = urlsplit(url)
    if parts.scheme != "https" or not parts.hostname:
        raise FetchError(url, "https 주소만 받습니다")
    host = parts.hostname
    try:
        infos = await asyncio.get_running_loop().getaddrinfo(host, parts.port or 443, type=socket.SOCK_STREAM)
    except OSError:
        raise FetchError(url, "주소의 호스트를 찾지 못함") from None
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if not ip.is_global:
            raise FetchError(url, "내부망 주소는 받지 않습니다")


def _name_from(url: str, resp: httpx.Response, given: str | None) -> str:
    if given:
        return given
    cd = resp.headers.get("content-disposition") or ""
    m = re.search(r"filename\*=UTF-8''([^;]+)", cd, re.I) or re.search(r'filename="?([^";]+)"?', cd, re.I)
    if m:
        return unquote(m.group(1))
    return unquote(urlsplit(url).path.rsplit("/", 1)[-1]) or "file"


async def fetch_one(db: AsyncSession, settings: Settings, item: FileIn, source: str) -> str:
    """URL 하나를 내려받아 보관함에 넣고 파일 id 를 돌려준다. 실패하면 FetchError."""
    url = item.url.strip()
    async with httpx.AsyncClient(timeout=FETCH_TIMEOUT_S, follow_redirects=False) as c:
        for _ in range(MAX_REDIRECTS + 1):
            await _check_url(url)
            try:
                async with c.stream("GET", url) as r:
                    if r.is_redirect and r.headers.get("location"):
                        url = urljoin(url, r.headers["location"])
                        continue
                    if r.status_code != 200:
                        raise FetchError(item.url, f"HTTP {r.status_code}")
                    try:
                        row = await store_stream(
                            db, settings, r.aiter_bytes(), name=_name_from(url, r, item.name),
                            mime=r.headers.get("content-type"), source=source,
                            declared=r.headers.get("content-length"),
                        )
                    except HTTPException as e:
                        raise FetchError(item.url, "파일이 너무 큼" if e.status_code == 413 else str(e.detail)) from None
                    return row.id
            except httpx.HTTPError as e:
                raise FetchError(item.url, f"내려받기 실패: {type(e).__name__}") from None
    raise FetchError(item.url, "넘겨주기가 너무 많음")


async def fetch_all(db: AsyncSession, settings: Settings, items: list[FileIn], sender: str) -> list[str]:
    source = f"inbox:{sender}"[:80]
    return [await fetch_one(db, settings, it, source) for it in items]


async def run_files(db: AsyncSession, session_id: Any, after_seq: int, before_seq: int | None) -> list[dict[str, Any]]:
    """그 실행 동안 봇들이 돌려준 파일(봇 답의 structured.files). 같은 파일은 한 번만."""
    q = select(Message).where(
        Message.session_id == session_id, Message.role == MessageRole.bot, Message.seq > after_seq
    )
    if before_seq is not None:
        q = q.where(Message.seq < before_seq)
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for m in (await db.execute(q.order_by(Message.seq))).scalars():
        for f in (m.structured or {}).get("files") or []:
            fid = f.get("id") if isinstance(f, dict) else None
            if fid and fid not in seen:
                seen.add(fid)
                out.append({"id": fid, "name": f.get("name"), "mime": f.get("mime"), "size": f.get("size"), "bot": m.bot_name})
    return out
