"""
FastAPI webhook server for TradingView paper trading system.
Receives TradingView alerts and processes paper trades.
"""

import json
import logging
from contextlib import asynccontextmanager
from typing import Optional

from fastapi import FastAPI, Query, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, field_validator, model_validator

from server.config import WEBHOOK_SECRET
from server.database import init_db, get_session, Signal
from server.portfolio import get_portfolio
from server.telegram_notifier import send_trade_notification, send_signal_skipped

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Lifespan: initialise DB on startup
# ---------------------------------------------------------------------------

@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    yield


# ---------------------------------------------------------------------------
# App
# ---------------------------------------------------------------------------

app = FastAPI(title="TradingView Webhook Server", lifespan=lifespan)


# ---------------------------------------------------------------------------
# Request model
# ---------------------------------------------------------------------------

class WebhookPayload(BaseModel):
    ticker: str
    action: str
    price: float
    market: str
    timeframe: Optional[str] = None
    strategy: Optional[str] = None

    @field_validator("action")
    @classmethod
    def validate_action(cls, v: str) -> str:
        normalised = v.lower()
        if normalised not in ("buy", "sell"):
            raise ValueError('action must be "buy" or "sell"')
        return normalised

    @field_validator("price")
    @classmethod
    def validate_price(cls, v: float) -> float:
        if v <= 0:
            raise ValueError("price must be > 0")
        return v

    @field_validator("market")
    @classmethod
    def validate_market(cls, v: str) -> str:
        normalised = v.upper()
        if normalised not in ("US", "IN"):
            raise ValueError('market must be "US" or "IN"')
        return normalised


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------

@app.get("/health")
async def health():
    """Health check — no auth required."""
    return {"status": "ok"}


@app.post("/webhook")
async def webhook(
    body: WebhookPayload,
    token: Optional[str] = Query(default=None),
):
    """
    Receive a TradingView alert, validate the token, and process the trade.
    """
    # --- Token validation ---
    if WEBHOOK_SECRET is None:
        raise HTTPException(status_code=500, detail="webhook secret not configured")

    if token != WEBHOOK_SECRET:
        raise HTTPException(status_code=403, detail="forbidden")

    # --- Main handler ---
    # Resolve portfolio (raises ValueError for unknown market)
    try:
        portfolio = get_portfolio(body.market)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    logger.info(f"Signal received: {body.ticker} {body.action} @ {body.price} ({body.market})")

    with get_session() as session:
        # a. Persist raw signal
        signal = Signal(
            ticker=body.ticker,
            market=body.market,
            action=body.action,
            price=body.price,
            timeframe=body.timeframe,
            strategy=body.strategy,
            raw_json=json.dumps(body.model_dump()),
        )
        session.add(signal)
        session.flush()  # assign signal.id

        # b/c. Reload cash from DB to survive restarts
        portfolio._load_cash_from_db(session)

        # d. Process the signal
        result = portfolio.process_signal(
            session, signal.id, body.ticker, body.action, body.price
        )

    # e/f. Send Telegram notification (outside the DB session)
    if result["executed"]:
        await send_trade_notification(
            result["trade"],
            result["portfolio_value"],
            portfolio.currency,
        )
        logger.info(f"Trade executed for {body.ticker}")
    else:
        await send_signal_skipped(body.ticker, body.market, result["reason"])
        logger.info(f"Signal skipped for {body.ticker}: {result['reason']}")

    # g. Return response
    return {
        "status": "ok",
        "executed": result["executed"],
        "reason": result["reason"],
    }
