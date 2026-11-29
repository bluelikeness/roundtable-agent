"""늦은 답 POST /internal/followup: 어댑터 토큰, 그 방에 표시 붙은 사용자 메시지(+봇 파일 첨부)로 넣어 실행."""

import asyncio
import uuid

import pytest
from sqlalchemy import select

from app.config import get_settings
from app.main import app
from app.models import ChatSession, Message
from tests.test_ws import fake_runner  # noqa: F401  러너 대역 픽스처를 그대로 쓴다

TOKEN = "followup-test-adapter-token"
H = {"X-Hub-Token": TOKEN}


@pytest.fixture
def settings():
    s = get_settings().model_copy(update={"adapter_token": TOKEN})
    app.dependency_overrides[get_settings] = lambda: s
    yield s
    app.dependency_overrides.pop(get_settings, None)


async def _room(db) -> ChatSession:
    s = ChatSession(title="은행나무")
    db.add(s)
    await db.commit()
    return s


async def test_needs_adapter_token(client, db, settings, fake_runner):  # noqa: F811
    s = await _room(db)
    body = {"bot": "pickle", "thread_id": str(s.id), "text": "완성"}
    assert (await client.post("/internal/followup", json=body)).status_code == 401
    assert (await client.post("/internal/followup", json=body, headers={"X-Hub-Token": "x"})).status_code == 401


async def test_posts_late_answer_with_files_and_runs(client, db, settings, fake_runner):  # noqa: F811
    s = await _room(db)
    up = await client.post(
        "/internal/files", content=b"mp4data",
        headers={**H, "Content-Type": "video/mp4", "X-File-Name": "clip.mp4", "X-Bot": "pickle"},
    )
    fid = up.json()["id"]
    r = await client.post(
        "/internal/followup",
        json={"bot": "pickle", "thread_id": str(s.id), "text": "영상 완성했어요", "files": [fid]},
        headers=H,
    )
    assert r.status_code == 200, r.text
    assert r.json()["session_id"] == str(s.id)
    msg = (await db.execute(select(Message).where(Message.session_id == s.id))).scalars().first()
    assert msg.raw == "[늦은 답: pickle] 영상 완성했어요"
    assert [a["id"] for a in msg.structured["attachments"]] == [fid]
    for _ in range(50):
        if fake_runner.sessions:
            break
        await asyncio.sleep(0.02)
    assert fake_runner.sessions and fake_runner.sessions[0].session_id == s.id


async def test_unknown_room_or_file_is_404(client, db, settings, fake_runner):  # noqa: F811
    s = await _room(db)
    r = await client.post(
        "/internal/followup", json={"bot": "pickle", "thread_id": str(uuid.uuid4()), "text": "x"}, headers=H
    )
    assert r.status_code == 404
    r = await client.post("/internal/followup", json={"bot": "pickle", "thread_id": "not-a-uuid", "text": "x"}, headers=H)
    assert r.status_code == 404
    r = await client.post(
        "/internal/followup",
        json={"bot": "pickle", "thread_id": str(s.id), "text": "x", "files": ["f_AAAAAAAAAAAAAAAAAAAAAA"]},
        headers=H,
    )
    assert r.status_code == 404
    r = await client.post("/internal/followup", json={"bot": "pickle", "thread_id": str(s.id), "text": " "}, headers=H)
    assert r.status_code == 422
