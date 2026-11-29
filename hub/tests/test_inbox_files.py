"""바깥 입구의 파일: 보낼 때는 URL 을 허브가 내려받아 첨부로, 답에는 그 실행에서 봇이 만든 파일(같은 토큰으로 받기)."""

import uuid
from pathlib import Path

import httpx
import pytest
from sqlalchemy import select

from app import inbox as inbox_mod
from app import inbox_files
from app.config import get_settings
from app.main import app
from app.models import ChatSession, HubFile, Message, MessageRole, Run, RunStatus
from tests.test_inbox import add_token
from tests.test_ws import fake_runner  # noqa: F401  러너 대역 픽스처를 그대로 쓴다

TOKEN = "rt_inbox-files-test-token-0123456789abcdef"
H = {"Authorization": f"Bearer {TOKEN}"}
PNG = b"\x89PNG\r\n\x1a\n" + b"\0" * 32


@pytest.fixture
async def settings(tmp_path):
    await add_token(TOKEN)
    s = get_settings().model_copy(
        update={"inbox_wait_s": 5, "files_dir": str(tmp_path / "files"), "file_max_mb": 1}
    )
    app.dependency_overrides[get_settings] = lambda: s
    inbox_mod._recent.clear()
    yield s
    app.dependency_overrides.pop(get_settings, None)
    inbox_mod._recent.clear()


@pytest.fixture
def web(monkeypatch):
    """바깥 파일 서버 대역. 주소 검사는 실제(공인 IP 확인) 대신 https 만 본다."""
    pages = {
        "https://cdn.example.com/leaf.png": httpx.Response(200, content=PNG, headers={"content-type": "image/png"}),
        "https://cdn.example.com/go": httpx.Response(302, headers={"location": "/leaf.png"}),
        "https://cdn.example.com/big": httpx.Response(200, content=b"x" * (2 * 1024 * 1024)),
    }
    real = httpx.AsyncClient

    def client(*a, **k):
        return real(*a, transport=httpx.MockTransport(lambda req: pages.get(str(req.url), httpx.Response(404))), **k)

    async def check(url):
        if not url.startswith("https://"):
            raise inbox_files.FetchError(url, "https 주소만 받습니다")

    monkeypatch.setattr(inbox_files.httpx, "AsyncClient", client)
    monkeypatch.setattr(inbox_files, "_check_url", check)


async def test_url_file_is_fetched_and_attached(client, db, settings, web, fake_runner):  # noqa: F811
    room = ChatSession(title="은행나무")
    db.add(room)
    await db.commit()
    r = await client.post(
        "/api/inbox",
        json={"room": "은행나무", "text": "이 사진 봐 줘", "files": [{"url": "https://cdn.example.com/go"}]},
        headers=H,
    )
    assert r.status_code == 200, r.text
    msg = (await db.execute(select(Message).where(Message.session_id == room.id))).scalars().first()
    att = msg.structured["attachments"]
    assert [(a["name"], a["mime"], a["size"]) for a in att] == [("leaf.png", "image/png", len(PNG))]
    assert (Path(settings.files_dir) / att[0]["id"]).read_bytes() == PNG


async def test_url_file_errors(client, db, settings, web):
    db.add(ChatSession(title="방"))
    await db.commit()
    for url, reason in [
        ("http://cdn.example.com/leaf.png", "https"),
        ("https://cdn.example.com/missing", "HTTP 404"),
        ("https://cdn.example.com/big", "너무 큼"),
    ]:
        r = await client.post("/api/inbox", json={"room": "방", "text": "x", "files": [{"url": url}]}, headers=H)
        assert r.status_code == 422, (url, r.text)
        assert r.json()["detail"] == "file_fetch_failed" and reason in r.json()["reason"]
    # 메시지는 넣지 않았다
    assert (await db.execute(select(Message))).scalars().first() is None


async def test_private_address_is_refused():
    with pytest.raises(inbox_files.FetchError):
        await inbox_files._check_url("https://127.0.0.1/x.png")
    with pytest.raises(inbox_files.FetchError):
        await inbox_files._check_url("https://10.0.0.5/x.png")
    with pytest.raises(inbox_files.FetchError):
        await inbox_files._check_url("ftp://example.com/x.png")


async def test_answer_carries_bot_files_and_token_download(client, db, settings):
    room = ChatSession(title="영상방")
    db.add(room)
    await db.commit()
    fid = "f_" + "v" * 20
    Path(settings.files_dir).mkdir(parents=True, exist_ok=True)
    (Path(settings.files_dir) / fid).write_bytes(b"video-bytes")
    db.add(HubFile(id=fid, name="leaf.mp4", mime="video/mp4", size=11, sha256="0" * 64, source="bot:pickle"))
    um = Message(id=uuid.uuid4(), session_id=room.id, role=MessageRole.user, raw="(피클에서 보낸 의견) 영상", seq=1)
    db.add(um)
    db.add(Message(session_id=room.id, role=MessageRole.bot, bot_name="pickle", raw="완성", seq=2,
                   structured={"files": [{"id": fid, "name": "leaf.mp4", "mime": "video/mp4", "size": 11}]}))
    db.add(Message(session_id=room.id, role=MessageRole.claude, raw="피클이 영상을 만들었습니다", seq=3,
                   structured={"kind": "final"}))
    await db.commit()
    run = Run(session_id=room.id, user_message_id=um.id, status=RunStatus.done)
    db.add(run)
    await db.commit()
    r = await client.get(f"/api/inbox/runs/{run.id}", headers=H)
    assert r.status_code == 200, r.text
    files = r.json()["files"]
    assert files == [{"id": fid, "name": "leaf.mp4", "mime": "video/mp4", "size": 11, "bot": "pickle",
                      "url": f"/api/inbox/runs/{run.id}/files/{fid}"}]
    got = await client.get(files[0]["url"], headers=H)
    assert got.status_code == 200 and got.content == b"video-bytes"
    assert (await client.get(files[0]["url"])).status_code == 401
    assert (await client.get(f"/api/inbox/runs/{run.id}/files/f_{'z' * 20}", headers=H)).status_code == 404
