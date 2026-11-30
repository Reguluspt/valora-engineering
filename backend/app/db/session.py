from typing import Generator
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker, Session
from app.core.config import get_settings

settings = get_settings()

# Create SQLAlchemy engine with pre-ping enabled to check connection liveness
engine = create_engine(
    settings.database_url,
    pool_pre_ping=True,
)

# Session factory for generating local database sessions
SessionLocal = sessionmaker(
    autocommit=False,
    autoflush=False,
    bind=engine,
)


def _open_guarded_case_session() -> Session:
    return SessionLocal(bind=engine.execution_options(isolation_level="READ COMMITTED"))


def get_db() -> Generator[Session, None, None]:
    """Dependency helper to yield a database session and ensure it is closed after use."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def get_case_state_db() -> Generator[Session, None, None]:
    """Own the read snapshot before the first authority query; no mutation locks."""
    bind = engine.execution_options(isolation_level="REPEATABLE READ") if engine.dialect.name == "postgresql" else engine
    db = SessionLocal(bind=bind)
    try:
        yield db
    finally:
        db.close()
