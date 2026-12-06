"""Claude API 어댑터 단위 테스트. 진짜 SDK 를 가짜 API(adapters/testing/fake_anthropic.py)에 프로세스 안에서 붙인다.

실제 Anthropic API·키는 쓰지 않는다(키 값은 테스트 전용).
"""

from __future__ import annotations

import anthropic
import httpx2
import pytest

pytest.importorskip("anthropic")

from adapters.base import AdapterConfig  # noqa: E402
from adapters.claude.adapter import ClaudeAdapter  # noqa: E402
from adapters.testing import fake_anthropic  # noqa: E402


def cfg(**claude) -> AdapterConfig:
    return AdapterConfig.model_validate(
        {
            "name": "claude-t",
            "description": "단위 테스트용",
            "min_interval_s": 0,
            "claude": {"model": "claude-opus-5-5", **claude},
        }
    )


def fake_client() -> anthropic.AsyncAnthropic:
    transport = httpx2.ASGITransport(app=fake_anthropic.app)
    return anthropic.AsyncAnthropic(
        api_key=fake_anthropic.KEY,
        base_url="http://fake-anthropic",
        max_retries=0,
        http_client=anthropic.DefaultAsyncHttpxClient(transport=transport),
    )


@pytest.fixture(autouse=True)
def _fake_state():
    fake_anthropic.state.update(broken=False, calls=0)
    yield
    fake_anthropic.state.update(broken=False, calls=0)


@pytest.fixture
async def claude(tmp_path):
    a = ClaudeAdapter(cfg(), tmp_path, client=fake_client())
    a.poll_s = 0.02
    return a


async def test_ask_keeps_history_per_thread(claude):
    r1 = await claude.ask("사과 하나", "ta", timeout_s=10)
    r2 = await claude.ask("바나나", "tb", timeout_s=10)
    r3 = await claude.ask("사과 둘", "ta", timeout_s=10)
    assert r1.ok and r1.raw == "echo: 사과 하나"
    assert r2.ok and "사과" not in r2.raw
    assert r3.ok and r3.raw == "echo: 사과 둘"
    hist = claude.threads["ta"].data["history"]
    assert [m["role"] for m in hist] == ["user", "assistant", "user", "assistant"]
    # 응답 블록은 SDK 가 준 그대로(dict) 붙인다
    assert hist[1]["content"][0] == {"type": "text", "text": "echo: 사과 하나"}
    assert len(claude.threads["tb"].data["history"]) == 2
    assert not set(r1.message_ids) & set(r3.message_ids)


async def test_buttons_and_tap(claude):
    r = await claude.ask("[claude:buttons] 식당", "tap", timeout_s=10)
    assert r.ok and r.needs_input
    buttons = r.structured["buttons"]
    assert [b["label"] for b in buttons] == ["예약", "다른 곳"]
    t = await claude.ask(f"[tap:{buttons[0]['action_id']}]", "tap", timeout_s=10)
    assert t.ok and "예약" in t.raw


async def test_confirmation_marker(claude):
    r = await claude.ask("[claude:confirm] 결제", "conf", timeout_s=10)
    assert r.ok
    assert r.structured["confirmation_required"]["action_id"] == "btn_confirm"
    assert "58,800원" in r.structured["confirmation_required"]["summary"]


async def test_rejected_key_is_login_required_until_login(claude):
    fake_anthropic.state["broken"] = True
    r = await claude.ask("안녕", "login", timeout_s=10)
    assert not r.ok and r.error == "login_required"
    st = await claude.status()
    assert st.available is False and st.reason == "login_required"
    # 실패한 질문은 다음 질문 때 기록에서 빠진다(답 없는 user 가 겹치지 않게)
    fake_anthropic.state["broken"] = False
    assert (await claude.login_complete()) == {"ok": True}
    r2 = await claude.ask("다시", "login", timeout_s=10)
    assert r2.ok and r2.raw == "echo: 다시"
    assert [m["content"] for m in claude.threads["login"].data["history"] if m["role"] == "user"] == ["다시"]


async def test_resend_of_same_text_does_not_call_twice(claude):
    thread = claude.threads.setdefault("rs", __import__("adapters.base", fromlist=["Thread"]).Thread(thread_id="rs"))
    await claude._send(thread, "[claude:slow] 천천히", None)
    first = claude._calls["rs"][1]
    await claude._send(thread, "[claude:slow] 천천히", None)
    assert claude._calls["rs"][1] is first
    first.cancel()


async def test_slow_answer_times_out(claude):
    r = await claude.ask("[claude:slow] 천천히", "slow", timeout_s=10)
    assert not r.ok and r.error == "timeout"
    assert fake_anthropic.state["calls"] == 1  # 재전송 시점에도 다시 부르지 않는다


async def test_missing_key_is_login_required(tmp_path, monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setenv("ANTHROPIC_API_KEY_FILE", str(tmp_path / "no-such-key"))
    a = ClaudeAdapter(cfg(), tmp_path)
    r = await a.ask("안녕", "nokey", timeout_s=10)
    assert not r.ok and r.error == "login_required"


async def test_probe_checks_key(claude):
    assert (await claude.probe())["available"] is True
    fake_anthropic.state["broken"] = True
    st = await claude.probe()
    assert st["available"] is False and st["reason"] == "login_required"


async def test_request_uses_fallbacks_effort_and_cache(tmp_path):
    seen: dict = {}
    app = fake_anthropic.app

    async def spy(scope, receive, send):
        if scope["type"] == "http" and scope["path"] == "/v1/messages":
            seen["headers"] = dict(scope["headers"])
            body = b""
            more = True
            while more:
                msg = await receive()
                body += msg.get("body", b"")
                more = msg.get("more_body", False)
            seen["body"] = __import__("json").loads(body)

            async def replay():
                return {"type": "http.request", "body": body, "more_body": False}

            return await app(scope, replay, send)
        return await app(scope, receive, send)

    client = anthropic.AsyncAnthropic(
        api_key=fake_anthropic.KEY,
        base_url="http://fake-anthropic",
        max_retries=0,
        http_client=anthropic.DefaultAsyncHttpxClient(transport=httpx2.ASGITransport(app=spy)),
    )
    a = ClaudeAdapter(cfg(effort="low"), tmp_path, client=client)
    a.poll_s = 0.02
    r = await a.ask("요청 모양", "shape", timeout_s=10)
    assert r.ok, r
    body = seen["body"]
    assert body["model"] == "claude-opus-5-5"
    assert body["fallbacks"] == "default"
    assert body["output_config"] == {"effort": "low"}
    assert body["cache_control"] == {"type": "ephemeral"}
    assert "thinking" not in body  # Opus 5.5 는 생각을 끌 수 없다: 보내지 않는다
    assert b"server-side-fallback-2026-07-01" in seen["headers"][b"anthropic-beta"]
