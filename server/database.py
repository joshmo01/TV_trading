"""
Database layer for TradingView webhook paper trading system.
Uses SQLAlchemy ORM with SQLite backend.
"""

from contextlib import contextmanager
from datetime import datetime
from typing import Generator
from sqlalchemy import create_engine, Column, Integer, String, Float, DateTime, ForeignKey
from sqlalchemy.orm import declarative_base, sessionmaker, Session
from sqlalchemy.pool import StaticPool
import os

from server.config import DATABASE_URL

# Create declarative base for ORM models
Base = declarative_base()

# Initialize engine and session factory (will be set up by init_db)
engine = None
SessionLocal = None


class Signal(Base):
    """Raw webhook payloads from TradingView."""
    __tablename__ = "signals"

    id = Column(Integer, primary_key=True, autoincrement=True)
    timestamp = Column(DateTime, default=datetime.utcnow)
    ticker = Column(String, nullable=False)
    market = Column(String, nullable=False)  # "US" or "IN"
    action = Column(String, nullable=False)  # "buy" or "sell"
    price = Column(Float, nullable=False)
    timeframe = Column(String, nullable=True)
    strategy = Column(String, nullable=True)
    raw_json = Column(String, nullable=False)  # Full JSON payload as string


class Trade(Base):
    """Paper trade records."""
    __tablename__ = "trades"

    id = Column(Integer, primary_key=True, autoincrement=True)
    signal_id = Column(Integer, ForeignKey("signals.id"), nullable=False)
    ticker = Column(String, nullable=False)
    market = Column(String, nullable=False)  # "US" or "IN"
    action = Column(String, nullable=False)  # "buy" or "sell"
    quantity = Column(Float, nullable=False)
    entry_price = Column(Float, nullable=False)
    exit_price = Column(Float, nullable=True)
    realized_pnl = Column(Float, nullable=True)
    status = Column(String, nullable=False)  # "open" or "closed"
    opened_at = Column(DateTime, default=datetime.utcnow)
    closed_at = Column(DateTime, nullable=True)


class PortfolioSnapshot(Base):
    """Portfolio state after each trade."""
    __tablename__ = "portfolio_snapshots"

    id = Column(Integer, primary_key=True, autoincrement=True)
    market = Column(String, nullable=False)  # "US" or "IN"
    cash = Column(Float, nullable=False)
    equity = Column(Float, nullable=False)
    total_value = Column(Float, nullable=False)
    snapped_at = Column(DateTime, default=datetime.utcnow)


def init_db() -> None:
    """Create all tables if they don't exist."""
    global engine, SessionLocal

    if engine is not None:
        return  # already initialized

    # Handle in-memory SQLite for testing
    db_url = DATABASE_URL
    if os.getenv("TESTING") == "1":
        db_url = "sqlite:///:memory:"
        # Use StaticPool so the same in-memory connection is shared across
        # threads (needed when FastAPI's TestClient runs the ASGI app in a
        # worker thread).
        engine = create_engine(
            db_url,
            echo=False,
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )
    else:
        engine = create_engine(db_url, echo=False)

    SessionLocal = sessionmaker(bind=engine, class_=Session)

    # Create all tables
    Base.metadata.create_all(engine)


@contextmanager
def get_session() -> Generator[Session, None, None]:
    """Context manager for database sessions. Use with `with get_session() as session:`"""
    if SessionLocal is None:
        raise RuntimeError("Database not initialized. Call init_db() first.")
    session = SessionLocal()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def close_db() -> None:
    """Dispose the database engine and reset globals."""
    global engine, SessionLocal
    if engine is not None:
        engine.dispose()
        engine = None
        SessionLocal = None
