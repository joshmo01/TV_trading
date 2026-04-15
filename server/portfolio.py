"""
Portfolio engine for TradingView webhook paper trading system.
Manages paper trading portfolios for US and IN markets.
"""

import math
from datetime import datetime, timezone

from server.config import POSITION_SIZE_PCT, US_STARTING_CAPITAL, IN_STARTING_CAPITAL
from server.database import Trade, PortfolioSnapshot


class Portfolio:
    """
    Paper trading portfolio for a single market.

    Positions are NOT stored in memory — always queried from DB.
    Only cash balance is tracked in-memory.
    """

    def __init__(self, market: str, starting_cash: float, currency: str):
        self.market = market
        self.currency = currency
        self.cash = starting_cash

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _get_open_trade(self, session, ticker: str):
        """Return the open Trade for this ticker+market, or None."""
        return (
            session.query(Trade)
            .filter(
                Trade.ticker == ticker,
                Trade.market == self.market,
                Trade.status == "open",
            )
            .first()
        )

    def _calc_equity(self, session) -> float:
        """Sum entry_price * quantity for all open trades in this market."""
        open_trades = (
            session.query(Trade)
            .filter(Trade.market == self.market, Trade.status == "open")
            .all()
        )
        return sum(t.entry_price * t.quantity for t in open_trades)

    def _take_snapshot(self, session) -> tuple[float, float, float]:
        """Insert a PortfolioSnapshot and return (cash, equity, total)."""
        equity = self._calc_equity(session)
        total = self.cash + equity
        snapshot = PortfolioSnapshot(
            market=self.market,
            cash=self.cash,
            equity=equity,
            total_value=total,
        )
        session.add(snapshot)
        return self.cash, equity, total

    def _load_cash_from_db(self, session) -> None:
        """Load cash from the most recent PortfolioSnapshot for this market, if any."""
        snapshot = (
            session.query(PortfolioSnapshot)
            .filter_by(market=self.market)
            .order_by(PortfolioSnapshot.snapped_at.desc())
            .first()
        )
        if snapshot:
            self.cash = snapshot.cash

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def process_signal(
        self, session, signal_id: int, ticker: str, action: str, price: float
    ) -> dict:
        """
        Process a BUY or SELL signal and return a result dict:
            {"executed": bool, "reason": str, "trade": Trade | None,
             "portfolio_value": float}
        """
        # Validate price before any DB work
        if price <= 0:
            return {
                "executed": False,
                "reason": f"invalid price: {price}",
                "trade": None,
                "portfolio_value": self.get_portfolio_value(session)["total"],
            }

        action = action.lower()

        if action == "buy":
            return self._process_buy(session, signal_id, ticker, price)
        elif action == "sell":
            return self._process_sell(session, signal_id, ticker, price)
        else:
            return {
                "executed": False,
                "reason": f"unknown action: {action}",
                "trade": None,
                "portfolio_value": self.cash + self._calc_equity(session),
            }

    def _process_buy(
        self, session, signal_id: int, ticker: str, price: float
    ) -> dict:
        # 1. Check for duplicate open position
        existing = self._get_open_trade(session, ticker)
        if existing is not None:
            return {
                "executed": False,
                "reason": "duplicate: position already open",
                "trade": None,
                "portfolio_value": self.cash + self._calc_equity(session),
            }

        # 2. Calculate position size
        equity = self._calc_equity(session)
        portfolio_value = self.cash + equity
        position_value = portfolio_value * POSITION_SIZE_PCT
        quantity = math.floor(position_value / price)

        if quantity == 0:
            return {
                "executed": False,
                "reason": "insufficient funds",
                "trade": None,
                "portfolio_value": portfolio_value,
            }

        # 3. Create trade (don't deduct cash yet)
        cost = quantity * price

        trade = Trade(
            signal_id=signal_id,
            ticker=ticker,
            market=self.market,
            action="buy",
            quantity=quantity,
            entry_price=price,
            status="open",
        )
        session.add(trade)
        session.flush()  # Assign trade.id before snapshot

        # 4. Update cash after flush succeeds
        self.cash -= cost

        # 5. Snapshot
        _, _, total_value = self._take_snapshot(session)

        return {
            "executed": True,
            "reason": "ok",
            "trade": trade,
            "portfolio_value": total_value,
        }

    def _process_sell(
        self, session, signal_id: int, ticker: str, price: float
    ) -> dict:
        # 1. Find open position
        trade = self._get_open_trade(session, ticker)
        if trade is None:
            return {
                "executed": False,
                "reason": "no open position for ticker",
                "trade": None,
                "portfolio_value": self.cash + self._calc_equity(session),
            }

        # 2. Calculate P&L and proceeds (don't update cash yet)
        realized_pnl = (price - trade.entry_price) * trade.quantity
        proceeds = price * trade.quantity

        # 3. Close the trade
        trade.exit_price = price
        trade.realized_pnl = realized_pnl
        trade.status = "closed"
        trade.closed_at = datetime.now(timezone.utc)
        session.flush()

        # 4. Update cash after flush succeeds
        self.cash += proceeds

        # 5. Snapshot
        _, _, total_value = self._take_snapshot(session)

        return {
            "executed": True,
            "reason": "ok",
            "trade": trade,
            "portfolio_value": total_value,
        }

    def get_portfolio_value(self, session) -> dict:
        """Return current portfolio breakdown."""
        equity = self._calc_equity(session)
        total = self.cash + equity
        return {
            "cash": self.cash,
            "equity": equity,
            "total": total,
            "currency": self.currency,
            "market": self.market,
        }


# ---------------------------------------------------------------------------
# Module-level singletons
# ---------------------------------------------------------------------------

US_PORTFOLIO = Portfolio(
    market="US",
    starting_cash=US_STARTING_CAPITAL,
    currency="USD",
)

IN_PORTFOLIO = Portfolio(
    market="IN",
    starting_cash=IN_STARTING_CAPITAL,
    currency="INR",
)


def get_portfolio(market: str) -> Portfolio:
    """Return US_PORTFOLIO or IN_PORTFOLIO based on market string."""
    market = market.upper()
    if market == "US":
        return US_PORTFOLIO
    if market == "IN":
        return IN_PORTFOLIO
    raise ValueError(f"Unknown market: {market!r}. Expected 'US' or 'IN'.")
