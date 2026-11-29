"""봇 메뉴 DM 보내기: 방 없이 그 봇에게만 보내고, 주고받은 글을 남긴다(창을 닫아도 답을 잃지 않음)."""

import asyncio

from app import bot_dm
from app.main import app
from app.models import HubFile


class _Monitor:
    def __init__(self, result=None, delay=0.0):
        self.calls = []
        self.result = result or {
            "ok": True, "raw": "반가워요", "error": None,
            "structured": {"files": [{"id": "f_abcdefghijklmnop", "name": "a.png", "mime": "image/png", "size": 3}]},
        }
        self.delay = delay

    def bot(self, name):
        return object()

    async def call_json(self, name, method, path, json=None, timeout=None):
        self.calls.append((name, method, path, json))
        await asyncio.sleep(self.delay)
        return self.result


def _use(monitor):
    old = getattr(app.state, "bot_monitor", None)
    app.state.bot_monitor = monitor
    return old


async def _wait_done(bot):
    for _ in range(200):
        if bot not in bot_dm._pending:
            return
        await asyncio.sleep(0.02)
    raise AssertionError("DM 이 끝나지 않음")


async def test_dm_returns_at_once_and_keeps_history(authed):
    fake = _Monitor(delay=0.2)
    old = _use(fake)
    try:
        r = await authed.post("/api/bots/pickle/dm", json={"text": "  안녕  "})
        assert r.status_code == 202, r.text
        body = r.json()
        assert body["pending"] is True and [i["role"] for i in body["items"]] == ["me"]
        # 답을 기다리는 동안 또 보내면 거절(순서가 섞이지 않게)
        assert (await authed.post("/api/bots/pickle/dm", json={"text": "또"})).status_code == 409
        await _wait_done("pickle")
        got = (await authed.get("/api/bots/pickle/dm")).json()
        assert got["pending"] is False
        assert [(i["role"], i["text"]) for i in got["items"]] == [("me", "안녕"), ("bot", "반가워요")]
        assert got["items"][1]["files"][0]["id"] == "f_abcdefghijklmnop"
        assert fake.calls == [("pickle", "POST", "/dm", {"text": "안녕"})]
        # after 뒤만
        first = got["items"][0]["id"]
        assert [i["role"] for i in (await authed.get(f"/api/bots/pickle/dm?after={first}")).json()["items"]] == ["bot"]
        # 다른 봇 기록은 섞이지 않는다
        assert (await authed.get("/api/bots/muse/dm")).json()["items"] == []
        assert (await authed.post("/api/bots/pickle/dm", json={"text": "   "})).status_code == 422
    finally:
        app.state.bot_monitor = old


async def test_dm_failure_is_kept_as_error(authed):
    old = _use(_Monitor(result={"ok": False, "raw": "", "error": "timeout"}))
    try:
        await authed.post("/api/bots/cue/dm", json={"text": "영상 만들어 줘"})
        await _wait_done("cue")
        items = (await authed.get("/api/bots/cue/dm")).json()["items"]
        assert items[-1]["role"] == "err" and "늦은 답" in items[-1]["text"]
    finally:
        app.state.bot_monitor = old


async def test_late_answer_for_dm_goes_to_history(client, db, authed):
    from app.config import get_settings

    s = get_settings().model_copy(update={"adapter_token": "dm-test-adapter-token"})
    app.dependency_overrides[get_settings] = lambda: s
    db.add(HubFile(id="f_latelatelatelate1", name="v.mp4", mime="video/mp4", size=10, sha256="0" * 64, source="bot:pickle"))
    await db.commit()
    token = "dm-test-adapter-token"
    try:
        r = await client.post(
        "/internal/followup",
            json={"bot": "pickle", "thread_id": "hub-dm", "text": "영상 완성!", "files": ["f_latelatelatelate1"]},
            headers={"X-Hub-Token": token},
        )
    finally:
        app.dependency_overrides.pop(get_settings, None)
    assert r.status_code == 200, r.text
    items = (await authed.get("/api/bots/pickle/dm")).json()["items"]
    assert items[-1]["role"] == "late" and items[-1]["text"] == "영상 완성!"
    assert items[-1]["files"] == [{"id": "f_latelatelatelate1", "name": "v.mp4", "mime": "video/mp4", "size": 10}]
