"""
Tests for server/portfolio.py

Run with:
    TESTING=1 python -m pytest server/test_portfolio.py -v
or:
    TESTING=1 python server/test_portfolio.py
"""

import os
import math
import sys

# Ensure TESTING=1 is set before any server imports
os.environ.setdefault("TESTING", "1")

import pytest

from server.database import init_db, get_session, Signal, Trade, PortfolioSnapshot
from server.config import POSITION_SIZE_PCT, US_STARTING_CAPITAL, IN_STARTING_CAPITAL
from server.portfolio import Portfolio, get_portfolio, US_PORTFOLIO, IN_PORTFOLIO


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture(autouse=True)
def fresh_db(monkeypatch):
    """
    Each test gets a fresh in-memory database and freshly constructed
    Portfolio instances so state doesn't bleed between tests.
    """
    import server.database as db_mod

    # Reset engine so init_db() re-creates everything in a new :memory: DB
    db_mod.engine = None
    db_mod.SessionLocal = None
    init_db()

    # Reset portfolio cash to starting values
    US_PORTFOLIO.cash = US_STARTING_CAPITAL
    IN_PORTFOLIO.cash = IN_STARTING_CAPITAL

    yield

    # Teardown: close DB after each test
    from server.database import close_db
    close_db()


def _insert_signal(session, ticker="AAPL", market="US", action="buy", price=150.0):
    """Helper: insert a dummy Signal and return it."""
    sig = Signal(
        ticker=ticker,
        market=market,
        action=action,
        price=price,
        raw_json='{"test": true}',
    )
    session.add(sig)
    session.flush()
    return sig


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------

class TestBuyExecution:
    def test_buy_executes_correctly(self):
        """BUY should open a trade with the right quantity and deduct cash."""
        portfolio = Portfolio(market="US", starting_cash=100_000.0, currency="USD")
        price = 100.0
        expected_quantity = math.floor(100_000.0 * POSITION_SIZE_PCT / price)
        expected_cost = expected_quantity * price

        with get_session() as session:
            sig = _insert_signal(session, price=price)
            result = portfolio.process_signal(session, sig.id, "AAPL", "buy", price)

            assert result["executed"] is True
            assert result["reason"] == "ok"
            assert result["trade"] is not None

            trade = result["trade"]
            assert trade.ticker == "AAPL"
            assert trade.market == "US"
            assert trade.action == "buy"
            assert trade.quantity == expected_quantity
            assert trade.entry_price == price
            assert trade.status == "open"

        assert math.isclose(portfolio.cash, 100_000.0 - expected_cost)

    def test_buy_updates_portfolio_value(self):
        """portfolio_value returned should equal cash + equity after BUY."""
        portfolio = Portfolio(market="US", starting_cash=50_000.0, currency="USD")
        price = 200.0

        with get_session() as session:
            sig = _insert_signal(session, price=price)
            result = portfolio.process_signal(session, sig.id, "AAPL", "buy", price)
            quantity = result["trade"].quantity

        equity = quantity * price
        expected_total = portfolio.cash + equity
        assert math.isclose(result["portfolio_value"], expected_total)

    def test_buy_inserts_portfolio_snapshot(self):
        """A PortfolioSnapshot row should be created after a BUY."""
        portfolio = Portfolio(market="US", starting_cash=100_000.0, currency="USD")

        with get_session() as session:
            sig = _insert_signal(session, price=150.0)
            portfolio.process_signal(session, sig.id, "AAPL", "buy", 150.0)

        with get_session() as session:
            snaps = session.query(PortfolioSnapshot).filter_by(market="US").all()
            snap_cash = snaps[0].cash if snaps else None
        assert len(snaps) == 1
        assert snap_cash == portfolio.cash

    def test_buy_zero_quantity_insufficient_funds(self):
        """If price is so high that floor(position_value/price)==0, reject."""
        portfolio = Portfolio(market="US", starting_cash=1.0, currency="USD")

        with get_session() as session:
            sig = _insert_signal(session, price=1_000_000.0)
            result = portfolio.process_signal(session, sig.id, "AAPL", "buy", 1_000_000.0)

        assert result["executed"] is False
        assert result["reason"] == "insufficient funds"
        assert result["trade"] is None
        # Cash should be unchanged
        assert portfolio.cash == 1.0


class TestSellExecution:
    def test_sell_closes_position_with_correct_pnl(self):
        """SELL should close the trade and calculate realized P&L correctly."""
        portfolio = Portfolio(market="US", starting_cash=100_000.0, currency="USD")
        buy_price = 100.0
        sell_price = 150.0

        # Open position — read quantity inside the session
        with get_session() as session:
            sig_buy = _insert_signal(session, action="buy", price=buy_price)
            buy_result = portfolio.process_signal(session, sig_buy.id, "AAPL", "buy", buy_price)
            quantity = buy_result["trade"].quantity

        cash_after_buy = portfolio.cash

        # Close position
        with get_session() as session:
            sig_sell = _insert_signal(session, action="sell", price=sell_price)
            sell_result = portfolio.process_signal(session, sig_sell.id, "AAPL", "sell", sell_price)

            assert sell_result["executed"] is True
            assert sell_result["reason"] == "ok"

            trade = sell_result["trade"]
            assert trade.status == "closed"
            assert trade.exit_price == sell_price
            assert trade.closed_at is not None

            expected_pnl = (sell_price - buy_price) * quantity
            assert math.isclose(trade.realized_pnl, expected_pnl)

        expected_cash = cash_after_buy + sell_price * quantity
        assert math.isclose(portfolio.cash, expected_cash)

    def test_sell_negative_pnl(self):
        """SELL at a loss should record negative realized_pnl."""
        portfolio = Portfolio(market="US", starting_cash=100_000.0, currency="USD")
        buy_price = 200.0
        sell_price = 150.0

        with get_session() as session:
            sig_buy = _insert_signal(session, action="buy", price=buy_price)
            buy_result = portfolio.process_signal(session, sig_buy.id, "TSLA", "buy", buy_price)
            quantity = buy_result["trade"].quantity

        with get_session() as session:
            sig_sell = _insert_signal(session, action="sell", price=sell_price)
            sell_result = portfolio.process_signal(session, sig_sell.id, "TSLA", "sell", sell_price)

            expected_pnl = (sell_price - buy_price) * quantity
            assert sell_result["executed"] is True
            assert sell_result["trade"].realized_pnl < 0
            assert math.isclose(sell_result["trade"].realized_pnl, expected_pnl)

    def test_sell_inserts_portfolio_snapshot(self):
        """A PortfolioSnapshot should be created after a SELL."""
        portfolio = Portfolio(market="US", starting_cash=100_000.0, currency="USD")

        with get_session() as session:
            sig_buy = _insert_signal(session, action="buy", price=100.0)
            portfolio.process_signal(session, sig_buy.id, "AAPL", "buy", 100.0)

        with get_session() as session:
            sig_sell = _insert_signal(session, action="sell", price=110.0)
            portfolio.process_signal(session, sig_sell.id, "AAPL", "sell", 110.0)

        with get_session() as session:
            snaps = session.query(PortfolioSnapshot).filter_by(market="US").all()
        assert len(snaps) == 2  # one from buy, one from sell


class TestDuplicateBuyRejected:
    def test_duplicate_buy_rejected(self):
        """A second BUY for the same ticker while a position is open must be rejected."""
        portfolio = Portfolio(market="US", starting_cash=100_000.0, currency="USD")

        with get_session() as session:
            sig1 = _insert_signal(session, action="buy", price=100.0)
            result1 = portfolio.process_signal(session, sig1.id, "AAPL", "buy", 100.0)

        assert result1["executed"] is True
        cash_after_first = portfolio.cash

        with get_session() as session:
            sig2 = _insert_signal(session, action="buy", price=105.0)
            result2 = portfolio.process_signal(session, sig2.id, "AAPL", "buy", 105.0)

        assert result2["executed"] is False
        assert result2["reason"] == "duplicate: position already open"
        assert result2["trade"] is None
        # Cash must not change
        assert portfolio.cash == cash_after_first

    def test_duplicate_buy_different_tickers_allowed(self):
        """BUYs for different tickers should both succeed."""
        portfolio = Portfolio(market="US", starting_cash=100_000.0, currency="USD")

        with get_session() as session:
            sig1 = _insert_signal(session, ticker="AAPL", action="buy", price=100.0)
            r1 = portfolio.process_signal(session, sig1.id, "AAPL", "buy", 100.0)

        with get_session() as session:
            sig2 = _insert_signal(session, ticker="TSLA", action="buy", price=200.0)
            r2 = portfolio.process_signal(session, sig2.id, "TSLA", "buy", 200.0)

        assert r1["executed"] is True
        assert r2["executed"] is True

    def test_duplicate_buy_allowed_after_close(self):
        """After a position is closed, a new BUY for the same ticker should succeed."""
        portfolio = Portfolio(market="US", starting_cash=100_000.0, currency="USD")

        with get_session() as session:
            sig_buy = _insert_signal(session, action="buy", price=100.0)
            portfolio.process_signal(session, sig_buy.id, "AAPL", "buy", 100.0)

        with get_session() as session:
            sig_sell = _insert_signal(session, action="sell", price=110.0)
            portfolio.process_signal(session, sig_sell.id, "AAPL", "sell", 110.0)

        with get_session() as session:
            sig_buy2 = _insert_signal(session, action="buy", price=115.0)
            result = portfolio.process_signal(session, sig_buy2.id, "AAPL", "buy", 115.0)

        assert result["executed"] is True


class TestOrphanSellRejected:
    def test_orphan_sell_rejected(self):
        """SELL without an open position must be rejected."""
        portfolio = Portfolio(market="US", starting_cash=100_000.0, currency="USD")

        with get_session() as session:
            sig = _insert_signal(session, action="sell", price=150.0)
            result = portfolio.process_signal(session, sig.id, "AAPL", "sell", 150.0)

        assert result["executed"] is False
        assert result["reason"] == "no open position for ticker"
        assert result["trade"] is None

    def test_orphan_sell_does_not_change_cash(self):
        """Cash must not change when an orphan SELL is rejected."""
        portfolio = Portfolio(market="US", starting_cash=100_000.0, currency="USD")
        original_cash = portfolio.cash

        with get_session() as session:
            sig = _insert_signal(session, action="sell", price=100.0)
            portfolio.process_signal(session, sig.id, "NVDA", "sell", 100.0)

        assert portfolio.cash == original_cash

    def test_sell_wrong_market_rejected(self):
        """A SELL for a ticker open in US should not match an IN portfolio query."""
        us_portfolio = Portfolio(market="US", starting_cash=100_000.0, currency="USD")
        in_portfolio = Portfolio(market="IN", starting_cash=500_000.0, currency="INR")

        with get_session() as session:
            sig_buy = _insert_signal(session, ticker="AAPL", market="US", action="buy", price=100.0)
            us_portfolio.process_signal(session, sig_buy.id, "AAPL", "buy", 100.0)

        with get_session() as session:
            sig_sell = _insert_signal(session, ticker="AAPL", market="IN", action="sell", price=110.0)
            result = in_portfolio.process_signal(session, sig_sell.id, "AAPL", "sell", 110.0)

        assert result["executed"] is False
        assert result["reason"] == "no open position for ticker"


class TestGetPortfolioValue:
    def test_get_portfolio_value_initial(self):
        """Initial portfolio value should equal starting cash with zero equity."""
        portfolio = Portfolio(market="US", starting_cash=100_000.0, currency="USD")

        with get_session() as session:
            value = portfolio.get_portfolio_value(session)

        assert value["cash"] == 100_000.0
        assert value["equity"] == 0.0
        assert value["total"] == 100_000.0
        assert value["currency"] == "USD"
        assert value["market"] == "US"

    def test_get_portfolio_value_after_buy(self):
        """Equity should reflect open trade value after BUY."""
        portfolio = Portfolio(market="US", starting_cash=100_000.0, currency="USD")
        price = 100.0

        with get_session() as session:
            sig = _insert_signal(session, price=price)
            result = portfolio.process_signal(session, sig.id, "AAPL", "buy", price)
            quantity = result["trade"].quantity
            value = portfolio.get_portfolio_value(session)

        assert math.isclose(value["equity"], quantity * price)
        assert math.isclose(value["cash"], 100_000.0 - quantity * price)
        assert math.isclose(value["total"], value["cash"] + value["equity"])


class TestGetPortfolioHelper:
    def test_get_portfolio_us(self):
        assert get_portfolio("US") is US_PORTFOLIO
        assert get_portfolio("us") is US_PORTFOLIO

    def test_get_portfolio_in(self):
        assert get_portfolio("IN") is IN_PORTFOLIO
        assert get_portfolio("in") is IN_PORTFOLIO

    def test_get_portfolio_invalid(self):
        with pytest.raises(ValueError):
            get_portfolio("JP")


# ---------------------------------------------------------------------------
# Standalone runner (no pytest required)
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    import traceback

    test_classes = [
        TestBuyExecution,
        TestSellExecution,
        TestDuplicateBuyRejected,
        TestOrphanSellRejected,
        TestGetPortfolioValue,
        TestGetPortfolioHelper,
    ]

    passed = 0
    failed = 0

    for cls in test_classes:
        instance = cls()
        methods = [m for m in dir(instance) if m.startswith("test_")]
        for method_name in methods:
            # Setup
            import server.database as db_mod
            db_mod.engine = None
            db_mod.SessionLocal = None
            init_db()
            US_PORTFOLIO.cash = US_STARTING_CAPITAL
            IN_PORTFOLIO.cash = IN_STARTING_CAPITAL

            try:
                getattr(instance, method_name)()
                print(f"  PASS  {cls.__name__}::{method_name}")
                passed += 1
            except Exception:
                print(f"  FAIL  {cls.__name__}::{method_name}")
                traceback.print_exc()
                failed += 1
            finally:
                from server.database import close_db
                close_db()

    print(f"\n{passed} passed, {failed} failed")
    sys.exit(0 if failed == 0 else 1)
