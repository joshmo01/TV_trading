"""
Tests for server/main.py (FastAPI webhook server).

Run with:
    TESTING=1 python -m pytest server/test_main.py -v
"""

import os

# Must be set before any server imports so config skips secrets validation
# and database uses :memory: SQLite.
os.environ.setdefault("TESTING", "1")
os.environ.setdefault("WEBHOOK_SECRET", "test-secret")

import pytest
from unittest.mock import AsyncMock, patch, MagicMock

from fastapi.testclient import TestClient

import server.database as db_mod
from server.database import init_db, close_db
from server.config import US_STARTING_CAPITAL, IN_STARTING_CAPITAL
from server.portfolio import US_PORTFOLIO, IN_PORTFOLIO


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture(autouse=True)
def fresh_db_and_app():
    """
    Each test gets:
    - a fresh in-memory SQLite database
    - reset portfolio cash balances
    - a patched Telegram Bot so no real HTTP calls are made
    """
    # Reset DB state
    db_mod.engine = None
    db_mod.SessionLocal = None
    init_db()

    # Reset portfolio cash
    US_PORTFOLIO.cash = US_STARTING_CAPITAL
    IN_PORTFOLIO.cash = IN_STARTING_CAPITAL

    # Patch Telegram Bot to avoid real network calls
    mock_bot_instance = MagicMock()
    mock_bot_instance.send_message = AsyncMock(return_value=None)
    mock_bot_cls = MagicMock(return_value=mock_bot_instance)

    with patch("server.telegram_notifier.Bot", mock_bot_cls):
        yield

    close_db()


@pytest.fixture()
def client():
    """Return a TestClient for the FastAPI app."""
    from server.main import app

    # The fresh_db fixture already called init_db(); patch it in the lifespan
    # so the TestClient startup doesn't overwrite the in-memory DB we just set up.
    with patch("server.main.init_db", lambda: None), \
         patch("server.main.WEBHOOK_SECRET", "test-secret"):
        with TestClient(app, raise_server_exceptions=False) as c:
            yield c


VALID_BUY = {
    "ticker": "QQQ",
    "action": "buy",
    "price": 450.00,
    "market": "US",
    "timeframe": "1h",
    "strategy": "MyStrategy",
}

VALID_SELL = {
    "ticker": "QQQ",
    "action": "sell",
    "price": 460.00,
    "market": "US",
    "timeframe": "1h",
    "strategy": "MyStrategy",
}


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------

class TestHealthEndpoint:
    def test_health_returns_200(self, client):
        response = client.get("/health")
        assert response.status_code == 200
        assert response.json() == {"status": "ok"}

    def test_health_no_auth_required(self, client):
        """Health check should work with no token at all."""
        response = client.get("/health")
        assert response.status_code == 200


class TestTokenValidation:
    def test_wrong_token_returns_403(self, client):
        response = client.post("/webhook?token=wrong-token", json=VALID_BUY)
        assert response.status_code == 403
        assert response.json() == {"detail": "forbidden"}

    def test_missing_token_returns_403(self, client):
        response = client.post("/webhook", json=VALID_BUY)
        assert response.status_code == 403
        assert response.json() == {"detail": "forbidden"}

    def test_valid_token_accepted(self, client):
        response = client.post("/webhook?token=test-secret", json=VALID_BUY)
        # Should not be 403
        assert response.status_code != 403

    def test_unconfigured_secret_returns_500(self, client):
        """When WEBHOOK_SECRET is None the server should return 500."""
        with patch("server.main.WEBHOOK_SECRET", None):
            response = client.post("/webhook?token=anything", json=VALID_BUY)
        assert response.status_code == 500
        assert response.json() == {"detail": "webhook secret not configured"}


class TestWebhookBuySignal:
    def test_valid_buy_executes_trade(self, client):
        response = client.post("/webhook?token=test-secret", json=VALID_BUY)
        assert response.status_code == 200
        data = response.json()
        assert data["status"] == "ok"
        assert data["executed"] is True
        assert data["reason"] == "ok"

    def test_buy_case_insensitive_action(self, client):
        payload = {**VALID_BUY, "action": "BUY"}
        response = client.post("/webhook?token=test-secret", json=payload)
        assert response.status_code == 200
        assert response.json()["executed"] is True

    def test_buy_case_insensitive_market(self, client):
        payload = {**VALID_BUY, "market": "us"}
        response = client.post("/webhook?token=test-secret", json=payload)
        assert response.status_code == 200
        assert response.json()["executed"] is True

    def test_duplicate_buy_not_executed(self, client):
        client.post("/webhook?token=test-secret", json=VALID_BUY)
        response = client.post("/webhook?token=test-secret", json=VALID_BUY)
        assert response.status_code == 200
        data = response.json()
        assert data["executed"] is False
        assert "duplicate" in data["reason"]

    def test_optional_fields_can_be_omitted(self, client):
        payload = {"ticker": "SPY", "action": "buy", "price": 500.0, "market": "US"}
        response = client.post("/webhook?token=test-secret", json=payload)
        assert response.status_code == 200
        assert response.json()["executed"] is True


class TestWebhookSellSignal:
    def test_sell_after_buy_closes_position(self, client):
        # Open position first
        buy_resp = client.post("/webhook?token=test-secret", json=VALID_BUY)
        assert buy_resp.json()["executed"] is True

        # Then sell
        sell_resp = client.post("/webhook?token=test-secret", json=VALID_SELL)
        assert sell_resp.status_code == 200
        data = sell_resp.json()
        assert data["status"] == "ok"
        assert data["executed"] is True
        assert data["reason"] == "ok"

    def test_orphan_sell_not_executed(self, client):
        """SELL without a prior BUY must not execute."""
        response = client.post("/webhook?token=test-secret", json=VALID_SELL)
        assert response.status_code == 200
        data = response.json()
        assert data["executed"] is False
        assert "no open position" in data["reason"]


class TestInvalidMarket:
    def test_invalid_market_returns_400(self, client):
        """Pydantic should reject an unknown market with a 422, not reach the handler."""
        payload = {**VALID_BUY, "market": "JP"}
        response = client.post("/webhook?token=test-secret", json=payload)
        # Pydantic validation failure → FastAPI returns 422 Unprocessable Entity
        assert response.status_code == 422

    def test_valid_in_market(self, client):
        payload = {
            "ticker": "NIFTY",
            "action": "buy",
            "price": 22000.0,
            "market": "IN",
        }
        response = client.post("/webhook?token=test-secret", json=payload)
        assert response.status_code == 200
        assert response.json()["executed"] is True


class TestPayloadValidation:
    def test_invalid_action_returns_422(self, client):
        payload = {**VALID_BUY, "action": "hold"}
        response = client.post("/webhook?token=test-secret", json=payload)
        assert response.status_code == 422

    def test_zero_price_returns_422(self, client):
        payload = {**VALID_BUY, "price": 0}
        response = client.post("/webhook?token=test-secret", json=payload)
        assert response.status_code == 422

    def test_negative_price_returns_422(self, client):
        payload = {**VALID_BUY, "price": -50.0}
        response = client.post("/webhook?token=test-secret", json=payload)
        assert response.status_code == 422

    def test_missing_required_field_returns_422(self, client):
        payload = {"ticker": "QQQ", "action": "buy", "market": "US"}  # no price
        response = client.post("/webhook?token=test-secret", json=payload)
        assert response.status_code == 422
