from collections.abc import Iterator
from datetime import timedelta
from uuid import uuid4

import pytest
import respx
from alembic import command
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Connection, Engine, create_engine, text
from sqlalchemy.orm import Session, sessionmaker

from app.config import Settings
from app.deps import get_clock
from app.integrations.xero.oauth import XeroOAuthClient
from app.integrations.xero.token_store import TokenStore
from app.main import create_app
from app.models import ConnectionStatus, XeroConnection
from tests.helpers import FakeClock, alembic_config, make_settings


@pytest.fixture(autouse=True)
def no_real_network(respx_mock: respx.MockRouter) -> None:
    """Tests never call Xero: in every test, a request that isn't mocked fails."""


@pytest.fixture
def settings() -> Settings:
    return make_settings()


@pytest.fixture(scope="session")
def engine() -> Iterator[Engine]:
    """The test database with a fresh schema built by the real migrations (not create_all)."""
    database_url = make_settings().database_url
    engine = create_engine(database_url)
    with engine.begin() as conn:
        conn.execute(text("DROP SCHEMA public CASCADE"))
        conn.execute(text("CREATE SCHEMA public"))
    command.upgrade(alembic_config(database_url), "head")
    yield engine
    engine.dispose()


@pytest.fixture
def connection(engine: Engine) -> Iterator[Connection]:
    """A connection inside a transaction that is rolled back after the test."""
    with engine.connect() as conn:
        transaction = conn.begin()
        yield conn
        transaction.rollback()


def _test_session_factory(connection: Connection) -> sessionmaker[Session]:
    # "create_savepoint": a commit() in app code only releases a savepoint, so the
    # outer test transaction still rolls everything back.
    return sessionmaker(
        bind=connection, join_transaction_mode="create_savepoint", expire_on_commit=False
    )


@pytest.fixture
def session(connection: Connection) -> Iterator[Session]:
    with _test_session_factory(connection)() as db_session:
        yield db_session


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


@pytest.fixture
def app(settings: Settings, connection: Connection, clock: FakeClock) -> FastAPI:
    app = create_app(settings)
    app.state.session_factory = _test_session_factory(connection)
    app.dependency_overrides[get_clock] = lambda: clock
    return app


@pytest.fixture
def client(app: FastAPI) -> Iterator[TestClient]:
    with TestClient(app, follow_redirects=False) as test_client:
        yield test_client


@pytest.fixture
def connected(app: FastAPI, session: Session, clock: FakeClock) -> XeroConnection:
    """The app connected to Xero a moment ago, with tokens "access-1" and "refresh-1"."""
    cipher = app.state.token_cipher
    connection = XeroConnection(
        tenant_id=uuid4(),
        tenant_name="Demo Company (US)",
        connection_id=uuid4(),
        access_token_enc=cipher.encrypt("access-1"),
        refresh_token_enc=cipher.encrypt("refresh-1"),
        access_expires_at=clock.now() + timedelta(minutes=30),
        status=ConnectionStatus.CONNECTED,
    )
    session.add(connection)
    session.commit()
    return connection


@pytest.fixture
def tokens(app: FastAPI, client: TestClient, settings: Settings, clock: FakeClock) -> TokenStore:
    oauth = XeroOAuthClient(app.state.http, "id", "secret", settings.xero_redirect_uri)
    return TokenStore(app.state.session_factory, oauth, app.state.token_cipher, clock)
