from fastapi import APIRouter
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from app.deps import SessionDep
from app.errors import DatabaseUnavailableError, error_responses

router = APIRouter(tags=["health"])


@router.get("/health", responses=error_responses(DatabaseUnavailableError))
def health(session: SessionDep) -> dict[str, str]:
    try:
        session.execute(text("SELECT 1"))
    except SQLAlchemyError as exc:
        raise DatabaseUnavailableError("Database is not reachable") from exc
    return {"status": "ok", "database": "ok"}
