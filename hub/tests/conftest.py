"""허브 테스트 공통. 실제 PostgreSQL(테스트 전용 DB)에 마이그레이션을 올려 쓴다.

DB 주소는 HUB_TEST_DATABASE_URL, 없으면 레포 루트 .env 의 postgres 계정으로 만든다.
"""

import asyncio
import os
from pathlib import Path

from tests.envfile import build_test_db_url

TEST_DB_URL = os.environ.get("HUB_TEST_DATABASE_URL") or build_test_db_url(
    Path(__file__).resolve().parents[2] / ".env"
)
if not TEST_DB_URL.rstrip("/").endswith("_test"):
    # 실수로 개발 DB 를 비우지 않도록 막는다
    raise RuntimeError("테스트 DB 이름은 _test 로 끝나야 합니다")

# app 을 import 하기 전에 설정을 테스트용으로 고정한다
os.environ["HUB_DATABASE_URL"] = TEST_DB_URL
os.environ["HUB_SECRET_KEY"] = "test-secret-key-0123456789abcdefghijklmnop"
os.environ["HUB_COOKIE_SECURE"] = "false"
# 파일 보관함은 임시 폴더에
os.environ["HUB_FILES_DIR"] = str(Path(__import__("tempfile").mkdtemp(prefix="hub-files-")))

import httpx  # noqa: E402
import pyotp  # noqa: E402
import pytest  # noqa: E402
from alembic import command  # noqa: E402
from alembic.config import Config  # noqa: E402
from sqlalchemy import text  # noqa: E402
from sqlalchemy.ext.asyncio import create_async_engine  # noqa: E402

from app.auth import hash_password, new_totp_secret  # noqa: E402
from app.db import get_sessionmaker  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Operator  # noqa: E402

HUB_DIR = Path(__file__).resolve().parents[1]
USERNAME = "operator"
PASSWORD = "correct horse battery staple"
TABLES = "bot_dm, inbox_token, hub_file, tool_call, run, message, bot_thread, session, session_group, bot, operator"


async def _reset_schema() -> None:
    eng = create_async_engine(TEST_DB_URL)
    async with eng.begin() as conn:
        await conn.execute(text("DROP SCHEMA public CASCADE"))
        await conn.execute(text("CREATE SCHEMA public"))
    await eng.dispose()


@pytest.fixture(scope="session", autouse=True)
def migrated_db():
    """테스트 DB 를 비우고 마이그레이션을 처음부터 올린다(마이그레이션 자체도 검증)."""
    cfg = Config(str(HUB_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(HUB_DIR / "alembic"))
    cfg.cmd_opts = type("Opts", (), {"x": [f"url={TEST_DB_URL}"]})()
    # downgrade 로 비우지 않는다: 되돌릴 수 없는 마이그레이션(열린 방 폐기 b5c6d7e8f9a0)이 있다
    asyncio.run(_reset_schema())
    command.upgrade(cfg, "head")
    yield


@pytest.fixture(autouse=True)
async def clean_tables():
    async with get_sessionmaker()() as db:
        await db.execute(text(f"TRUNCATE {TABLES} RESTART IDENTITY CASCADE"))
        await db.commit()
    yield


@pytest.fixture
async def db():
    async with get_sessionmaker()() as s:
        yield s


@pytest.fixture
async def operator(db) -> tuple[Operator, str]:
    secret = new_totp_secret()
    op = Operator(username=USERNAME, password_hash=hash_password(PASSWORD), totp_secret=secret)
    db.add(op)
    await db.commit()
    return op, secret


@pytest.fixture
async def client():
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://hub.test") as c:
        yield c


def totp_now(secret: str) -> str:
    return pyotp.TOTP(secret).now()


@pytest.fixture
async def authed(client, operator):
    """로그인된 클라이언트."""
    _, secret = operator
    r = await client.post(
        "/api/auth/login", json={"username": USERNAME, "password": PASSWORD, "totp": totp_now(secret)}
    )
    assert r.status_code == 200, r.text
    return client
