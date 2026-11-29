"""바깥 입구 토큰: 봇×기기마다 발급·폐기, 보낸이 이름 고정, 안내문 DM."""

import pytest
from sqlalchemy import select

from app import inbox as inbox_mod
from app.main import app
from app.models import ChatSession, Message
from tests.test_ws import fake_runner  # noqa: F401  러너 대역 픽스처를 그대로 쓴다


@pytest.fixture(autouse=True)
def _clear_rate():
    inbox_mod._recent.clear()
    yield
    inbox_mod._recent.clear()


async def _issue(client, name="피클@갤럭시 노트9", bot="pickle", device="samsung SM-N960N · e6fa27"):
    r = await client.post("/api/inbox/tokens", json={"name": name, "bot": bot, "device": device})
    assert r.status_code == 201, r.text
    return r.json()


async def test_issue_needs_login(client):
    r = await client.post("/api/inbox/tokens", json={"name": "x"})
    assert r.status_code == 401


async def test_issued_token_opens_inbox_and_fixes_sender(authed, db, fake_runner):  # noqa: F811
    # 토큰이 없으면 입구는 닫혀 있다
    r = await authed.post("/api/inbox", json={"room": "방", "text": "x"}, headers={"Authorization": "Bearer nope"})
    assert r.status_code == 404
    got = await _issue(authed)
    token = got["token"]
    assert token.startswith("rt_") and got["item"]["hint"] == token[:7]
    assert token in got["guide"] and "/api/inbox" in got["guide"] and "피클@갤럭시 노트9" in got["guide"]
    room = ChatSession(title="주말 회의방")
    db.add(room)
    await db.commit()
    r = await authed.post(
        "/api/inbox",
        json={"room": "주말 회의방", "text": "토요일이 좋아요", "from": "뮤즈"},  # 다른 봇인 척해도
        headers={"Authorization": f"Bearer {token}"},
    )
    assert r.status_code == 200, r.text
    msg = (await db.execute(select(Message).where(Message.session_id == room.id))).scalars().first()
    assert msg.raw == "(피클@갤럭시 노트9에서 보낸 의견) 토요일이 좋아요"
    items = (await authed.get("/api/inbox/tokens")).json()["items"]
    assert items[0]["last_used_at"] is not None
    assert "token_hash" not in items[0]


async def test_revoked_token_is_rejected(authed, db):
    keep = await _issue(authed, name="뮤즈@갤럭시 노트9", bot="muse")
    got = await _issue(authed)
    r = await authed.delete(f"/api/inbox/tokens/{got['item']['id']}")
    assert r.status_code == 204
    r = await authed.post(
        "/api/inbox", json={"room": "a", "text": "b"}, headers={"Authorization": f"Bearer {got['token']}"}
    )
    assert r.status_code == 401
    # 같은 이름은 폐기한 뒤에 다시 발급할 수 있다
    again = await _issue(authed)
    assert again["token"] != got["token"]
    assert keep["token"] != again["token"]


async def test_same_active_name_and_bad_name(authed):
    await _issue(authed)
    r = await authed.post("/api/inbox/tokens", json={"name": "피클@갤럭시 노트9"})
    assert r.status_code == 409
    r = await authed.post("/api/inbox/tokens", json={"name": "피클(노트9)"})
    assert r.status_code == 422


class _FakeMonitor:
    def __init__(self):
        self.calls = []

    async def call_json(self, name, method, path, json=None, timeout=None):
        self.calls.append((name, method, path, json))
        return {"ok": True, "raw": "원탁 설정 완료", "error": None}


async def test_dm_sends_guide_to_bot(authed):
    got = await _issue(authed)
    old = getattr(app.state, "bot_monitor", None)
    fake = _FakeMonitor()
    app.state.bot_monitor = fake
    try:
        r = await authed.post(f"/api/inbox/tokens/{got['item']['id']}/dm", json={"token": "rt_wrong-token-value"})
        assert r.status_code == 422
        r = await authed.post(f"/api/inbox/tokens/{got['item']['id']}/dm", json={"token": got["token"]})
        assert r.status_code == 200, r.text
        assert r.json() == {"ok": True, "reply": "원탁 설정 완료", "error": None}
        name, method, path, body = fake.calls[0]
        assert (name, method, path) == ("pickle", "POST", "/dm") and got["token"] in body["text"]
    finally:
        app.state.bot_monitor = old
