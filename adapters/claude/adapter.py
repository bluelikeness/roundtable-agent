"""Claude API 어댑터. 화면 없이 Anthropic Messages API 로 답하는 봇.

휴대폰·앱 경로 봇과 달리 보내기가 곧 API 호출이다. 호출은 배경 태스크로 돌리고(_send 는 send_s 안에 끝나야 한다),
_collect 가 끝난 답을 돌려준다. 대화 기록은 스레드(thread.data["history"])에 그대로 쌓아 매번 함께 보낸다.
기록은 덧붙이기만 한다: 답을 받지 못한 마지막 질문만 다음 질문 때 지운다(응답 블록은 손대지 않는다).

로그인 상태 = API 키. 키는 compose secret(/run/secrets/anthropic_api_key) 또는 env ANTHROPIC_API_KEY 로 받는다.
키를 로그·스레드 파일에 남기지 않는다. 키가 없거나 API 가 거부(401·403)하면 login_required.

답 안의 표기를 structured 로 옮긴다(다른 봇·Mock 과 같은 표기).
  [버튼: X]        buttons (다음 [tap:btn_N] 은 "X 를 골랐다" 는 글로 보낸다)
  [확정: 요약]      confirmation_required (action_id btn_confirm)
"""

from __future__ import annotations

import asyncio
import logging
import os
import re
from pathlib import Path
from typing import Any

import anthropic
from pydantic import BaseModel

from adapters.base import (
    AdapterConfig,
    AdapterError,
    BackendDown,
    BotAdapter,
    Button,
    CodeLogin,
    Confirmation,
    Link,
    LoginFlow,
    LoginRequired,
    RateLimited,
    RawMessage,
    Structured,
    Thread,
)

log = logging.getLogger(__name__)

BUTTON_RE = re.compile(r"\[버튼:\s*([^\]]+?)\s*\]")
CONFIRM_RE = re.compile(r"\[확정:\s*([^\]]+?)\s*\]")
URL_RE = re.compile(r"https?://[^\s\]\)>]+")
CONFIRM_ACTION = "btn_confirm"
FALLBACK_BETA = "server-side-fallback-2026-07-01"
DEFAULT_KEY_FILE = "/run/secrets/anthropic_api_key"

DEFAULT_SYSTEM = (
    "당신은 여러 AI 비서가 함께 쓰는 허브 '원탁'의 참여자 Claude 입니다. 질문은 허브의 진행자가 전달합니다. "
    "한국어로 묻으면 한국어로, 간결하게 답하세요. "
    "고를 것을 제시할 때는 각 선택지를 [버튼: 선택지] 로 적고, "
    "되돌리기 어려운 일을 진행하기 전에 확인이 필요하면 [확정: 무엇을 하는지 한 줄] 을 적으세요."
)


class ClaudeSettings(BaseModel):
    model: str = "claude-opus-5-5"
    # Claude Opus 5.5 는 생각을 끌 수 없다. 대화형 답은 medium 으로 충분하고, 기본값도 medium 이다
    effort: str = "medium"
    max_tokens: int = 16000
    system: str = DEFAULT_SYSTEM
    # 안전 분류기가 거절하면 같은 호출 안에서 다른 모델로 다시 답하게 한다(server-side fallback)
    fallbacks: bool = True
    request_timeout_s: float = 600


def read_api_key() -> str:
    path = Path(os.environ.get("ANTHROPIC_API_KEY_FILE", DEFAULT_KEY_FILE))
    try:
        key = path.read_text(encoding="utf-8").strip()
    except OSError:
        key = ""
    return key or os.environ.get("ANTHROPIC_API_KEY", "").strip()


class ClaudeAdapter(BotAdapter):
    def __init__(self, config: AdapterConfig, state_dir: str | Path, token: str = "", client: Any = None):
        super().__init__(config, state_dir, token)
        self.settings = ClaudeSettings.model_validate((config.model_extra or {}).get("claude") or {})
        self._injected = client  # 단위 테스트가 넣는 가짜 클라이언트
        self._client: Any = None
        self._client_key = ""
        self._key_rejected = False
        # thread_id → 받은 답 / 실패 / 진행 중 호출(보낸 글, 태스크)
        self._inbox: dict[str, list[RawMessage]] = {}
        self._errors: dict[str, AdapterError] = {}
        self._calls: dict[str, tuple[str, asyncio.Task]] = {}

    # --- API 키·클라이언트 ----------------------------------------------------

    def _api(self) -> Any:
        if self._injected is not None:
            return self._injected
        key = read_api_key()
        if self._client is None or key != self._client_key:
            # base_url 은 SDK 가 env ANTHROPIC_BASE_URL 에서 읽는다(계약 테스트의 가짜 API)
            self._client = anthropic.AsyncAnthropic(api_key=key, timeout=self.settings.request_timeout_s)
            self._client_key = key
        return self._client

    async def _ensure_ready(self) -> None:
        if self._injected is None and not read_api_key():
            raise LoginRequired("Anthropic API 키가 없음(.env 의 ANTHROPIC_API_KEY)")
        if self._key_rejected:
            raise LoginRequired("Anthropic API 가 키를 거부함")

    async def _probe(self) -> None:
        await self._ensure_ready()
        try:
            await self._api().models.retrieve(self.settings.model)  # 토큰을 쓰지 않는 확인
        except Exception as e:  # noqa: BLE001 - 아래에서 종류별로 바꾼다
            err = self._map_error(e)
            if isinstance(err, LoginRequired):
                raise err from None
            raise BackendDown(str(err)) from None

    async def _login_flow(self) -> LoginFlow:
        async def submit(payload: dict[str, Any]) -> dict[str, Any]:
            if not payload.get("code"):
                return {"ok": False, "next": "code"}
            self._key_rejected = False
            try:
                await self._probe()
            except AdapterError:
                return {"ok": False, "next": "code"}
            return {"ok": True}

        async def complete() -> None:
            self._key_rejected = False

        return CodeLogin(
            hint=(
                "API 키는 화면에서 받지 않습니다. .env 의 ANTHROPIC_API_KEY 를 고치고 "
                "'docker compose up -d claude' 로 다시 띄운 뒤 아무 글자나 넣으면 키를 다시 확인합니다."
            ),
            submit=submit,
            complete=complete,
        )

    def _map_error(self, e: Exception) -> AdapterError:
        if isinstance(e, AdapterError):
            return e
        if isinstance(e, (anthropic.AuthenticationError, anthropic.PermissionDeniedError)):
            self._key_rejected = True
            return LoginRequired(f"Anthropic API 가 키를 거부함(HTTP {e.status_code})")
        if isinstance(e, anthropic.RateLimitError):
            return RateLimited("Anthropic API 사용량 한도")
        if isinstance(e, anthropic.APIStatusError):
            return BackendDown(f"Anthropic API 오류 HTTP {e.status_code}: {e.message[:200]}")
        if isinstance(e, anthropic.APIConnectionError):
            return BackendDown(f"Anthropic API 에 연결하지 못함: {e}")
        return BackendDown(f"Anthropic API 호출 실패: {type(e).__name__}: {e}")

    # --- 송수신 -------------------------------------------------------------

    def reply_quiet_s(self) -> float:
        return 0.0  # API 답은 한 번에 다 온다

    async def _send(self, thread: Thread, text: str, tap: str | None) -> None:
        tid = thread.thread_id
        if tap is not None:
            label = thread.data.get("buttons", {}).get(tap)
            if tap == CONFIRM_ACTION:
                label = "확정"
            text = f"'{label or tap}' 을(를) 골랐습니다. {text}".strip()

        running = self._calls.get(tid)
        if running and running[0] == text and not running[1].done():
            return  # 같은 글을 다시 보내라는 것(재전송): 이미 묻는 중이니 그 답을 기다린다
        if running:
            running[1].cancel()

        history: list[dict[str, Any]] = thread.data.setdefault("history", [])
        if history and history[-1]["role"] == "user":
            history.pop()  # 답을 받지 못한 앞 질문
        history.append({"role": "user", "content": text})
        self._inbox[tid] = []
        self._errors.pop(tid, None)
        task = asyncio.get_running_loop().create_task(self._call(thread), name=f"claude:{tid}")
        self._calls[tid] = (text, task)

    async def _call(self, thread: Thread) -> None:
        tid = thread.thread_id
        s = self.settings
        kwargs: dict[str, Any] = {
            "model": s.model,
            "max_tokens": s.max_tokens,
            "messages": list(thread.data["history"]),
            "output_config": {"effort": s.effort},
            "cache_control": {"type": "ephemeral"},
        }
        if s.system:
            kwargs["system"] = s.system
        try:
            api = self._api()
            if s.fallbacks:
                resp = await api.beta.messages.create(betas=[FALLBACK_BETA], fallbacks="default", **kwargs)
            else:
                resp = await api.messages.create(**kwargs)
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001 - 오류는 _collect 가 AdapterError 로 알린다
            self._errors[tid] = self._map_error(e)
            log.warning("Claude API 호출 실패: %s", self._errors[tid])
            return

        text = "".join(getattr(b, "text", "") for b in resp.content if b.type == "text").strip()
        if resp.stop_reason == "refusal":
            category = getattr(resp.stop_details, "category", None) if resp.stop_details else None
            text = text or f"(Claude 가 이 요청에는 답하지 않았습니다{f': {category}' if category else ''})"
        elif resp.stop_reason == "max_tokens":
            text += "\n\n(답이 길이 제한에 걸려 잘렸습니다)"
        if not text:
            text = "(빈 답)"
        # 응답 블록(생각·fallback 포함)은 바꾸지 않고 그대로 기록에 붙인다
        thread.data["history"].append({"role": "assistant", "content": resp.to_dict()["content"]})
        seq = int(thread.data.get("seq", 0)) + 1
        thread.data["seq"] = seq
        usage = resp.usage
        log.info(
            "Claude 답 %s: 입력 %s(캐시 %s)·출력 %s 토큰, %s",
            tid, usage.input_tokens, getattr(usage, "cache_read_input_tokens", 0), usage.output_tokens, resp.stop_reason,
        )
        self._inbox[tid] = [RawMessage(id=f"{tid}#{seq}", text=text)]

    async def _collect(self, thread: Thread, deadline: float) -> list[RawMessage]:
        err = self._errors.get(thread.thread_id)
        if err is not None:
            raise err
        return list(self._inbox.get(thread.thread_id, []))

    async def _extract(self, msgs: list[RawMessage]) -> tuple[str, Structured]:
        raw = "\n\n".join(m.text for m in msgs)
        s = Structured()
        labels = BUTTON_RE.findall(raw)
        if labels:
            s.buttons = [Button(label=lb, action_id=f"btn_{i + 1}") for i, lb in enumerate(labels)]
        links = [Link(title=u, url=u) for u in dict.fromkeys(URL_RE.findall(raw))]
        if links:
            s.links = links
        m = CONFIRM_RE.search(raw)
        if m:
            s.confirmation_required = Confirmation(summary=m.group(1), action_id=CONFIRM_ACTION)
        return raw, s

    def _remember(self, thread: Thread, structured: Structured, count: int) -> None:
        thread.data["buttons"] = {b.action_id: b.label for b in structured.buttons or []}
        super()._remember(thread, structured, count)

    async def _on_reset(self, thread: Thread | None) -> None:
        tids = [thread.thread_id] if thread else list(self._calls)
        for tid in tids:
            call = self._calls.pop(tid, None)
            if call:
                call[1].cancel()
            self._inbox.pop(tid, None)
            self._errors.pop(tid, None)
