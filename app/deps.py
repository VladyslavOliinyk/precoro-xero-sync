"""FastAPI dependencies: the only place where endpoints get settings, sessions and services.

Shared objects (settings, session factory) live on `app.state`, created in `create_app()`,
so there are no module-level globals and tests can build an app with their own settings.
"""

import time
from collections.abc import Callable, Iterator
from typing import Annotated

import httpx
from fastapi import Depends, Request
from sqlalchemy import Engine
from sqlalchemy.orm import Session, sessionmaker

from app.clock import Clock, SystemClock
from app.config import Settings
from app.integrations.xero.accounting import XeroAccounting
from app.integrations.xero.client import XeroClient
from app.integrations.xero.oauth import XeroOAuthClient
from app.integrations.xero.token_store import TokenStore
from app.security import TokenCipher
from app.services.account_service import AccountService
from app.services.bill_service import BillService
from app.services.connection_service import ConnectionService
from app.services.supplier_service import SupplierService


def get_settings(request: Request) -> Settings:
    settings: Settings = request.app.state.settings
    return settings


def get_session_factory(request: Request) -> sessionmaker[Session]:
    factory: sessionmaker[Session] = request.app.state.session_factory
    return factory


SessionFactoryDep = Annotated[sessionmaker[Session], Depends(get_session_factory)]


def get_session(session_factory: SessionFactoryDep) -> Iterator[Session]:
    # Services own transactions (explicit commit); closing rolls back anything left open.
    with session_factory() as session:
        yield session


def get_lock_engine(request: Request) -> Engine:
    engine: Engine = request.app.state.lock_engine
    return engine


def get_clock() -> Clock:
    return SystemClock()


def get_http_client(request: Request) -> httpx.Client:
    http: httpx.Client = request.app.state.http
    return http


def get_token_cipher(request: Request) -> TokenCipher:
    cipher: TokenCipher = request.app.state.token_cipher
    return cipher


SettingsDep = Annotated[Settings, Depends(get_settings)]
SessionDep = Annotated[Session, Depends(get_session)]
ClockDep = Annotated[Clock, Depends(get_clock)]
HttpClientDep = Annotated[httpx.Client, Depends(get_http_client)]
TokenCipherDep = Annotated[TokenCipher, Depends(get_token_cipher)]


def get_oauth_client(settings: SettingsDep, http: HttpClientDep) -> XeroOAuthClient:
    return XeroOAuthClient(
        http,
        client_id=settings.xero_client_id,
        client_secret=settings.xero_client_secret.get_secret_value(),
        redirect_uri=settings.xero_redirect_uri,
    )


OAuthClientDep = Annotated[XeroOAuthClient, Depends(get_oauth_client)]


def get_token_store(
    session_factory: SessionFactoryDep,
    oauth: OAuthClientDep,
    cipher: TokenCipherDep,
    clock: ClockDep,
) -> TokenStore:
    return TokenStore(session_factory, oauth, cipher, clock)


TokenStoreDep = Annotated[TokenStore, Depends(get_token_store)]


def get_sleep() -> Callable[[float], None]:
    return time.sleep


def get_xero(
    settings: SettingsDep,
    http: HttpClientDep,
    tokens: TokenStoreDep,
    sleep: Annotated[Callable[[float], None], Depends(get_sleep)],
) -> XeroAccounting:
    client = XeroClient(
        http,
        tokens,
        max_retries=settings.xero_max_retries,
        max_retry_wait=settings.xero_max_retry_wait_seconds,
        sleep=sleep,
    )
    return XeroAccounting(client)


XeroDep = Annotated[XeroAccounting, Depends(get_xero)]


def get_connection_service(
    session: SessionDep,
    oauth: OAuthClientDep,
    tokens: TokenStoreDep,
    cipher: TokenCipherDep,
    clock: ClockDep,
) -> ConnectionService:
    return ConnectionService(session, oauth, tokens, cipher, clock)


ConnectionServiceDep = Annotated[ConnectionService, Depends(get_connection_service)]


def get_supplier_service(session: SessionDep, xero: XeroDep) -> SupplierService:
    return SupplierService(session, xero)


SupplierServiceDep = Annotated[SupplierService, Depends(get_supplier_service)]


def get_account_service(session: SessionDep, xero: XeroDep) -> AccountService:
    return AccountService(session, xero)


AccountServiceDep = Annotated[AccountService, Depends(get_account_service)]


def get_bill_service(
    session: SessionDep,
    lock_engine: Annotated[Engine, Depends(get_lock_engine)],
    xero: XeroDep,
    clock: ClockDep,
) -> BillService:
    return BillService(session, lock_engine, xero, clock)


BillServiceDep = Annotated[BillService, Depends(get_bill_service)]
