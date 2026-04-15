"""
Telegram notifications for TradingView paper trading system.
Handles async sending of trade execution and signal skip notifications.
"""

import sys
from telegram import Bot

from server.config import TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID


async def send_trade_notification(trade, portfolio_value: float, currency: str) -> None:
    """
    Send a Telegram message for a trade execution.

    Args:
        trade: SQLAlchemy Trade object with fields: ticker, market, action, quantity,
               entry_price, exit_price, realized_pnl
        portfolio_value: Current total portfolio value
        currency: Currency symbol ("$" for USD, "₹" for INR)

    Does not raise exceptions; logs errors to stderr and returns silently.
    """
    # Skip if not configured
    if TELEGRAM_BOT_TOKEN is None or TELEGRAM_CHAT_ID is None:
        return

    try:
        # Format the message based on action (buy/sell)
        if trade.action.lower() == "buy":
            message = (
                f"🟢 BUY {trade.ticker} @ {currency}{trade.entry_price:.2f}\n"
                f"📦 {int(trade.quantity)} shares | {currency}{trade.quantity * trade.entry_price:,.2f} allocated\n"
                f"💼 {trade.market} Portfolio: {currency}{portfolio_value:,.2f} total"
            )
        elif trade.action.lower() == "sell":
            pnl = trade.realized_pnl if trade.realized_pnl is not None else 0.0
            pnl_str = f"+{currency}{pnl:,.2f}" if pnl >= 0 else f"{currency}{pnl:,.2f}"
            message = (
                f"🔴 SELL {trade.ticker} @ {currency}{trade.exit_price:.2f}\n"
                f"📦 {int(trade.quantity)} shares | P&L: {pnl_str}\n"
                f"💼 {trade.market} Portfolio: {currency}{portfolio_value:,.2f} total"
            )
        else:
            # Unknown action, don't send
            return

        # Send via Telegram
        bot = Bot(token=TELEGRAM_BOT_TOKEN)
        await bot.send_message(chat_id=TELEGRAM_CHAT_ID, text=message)

    except Exception as e:
        # Log error to stderr but don't raise
        print(f"Error sending Telegram trade notification: {e}", file=sys.stderr)


async def send_signal_skipped(ticker: str, market: str, reason: str) -> None:
    """
    Send a notification when a signal is received but not executed.

    Args:
        ticker: Stock ticker symbol
        market: Market (US or IN)
        reason: Why the signal was skipped

    Does not raise exceptions; logs errors to stderr and returns silently.
    """
    # Skip if not configured
    if TELEGRAM_BOT_TOKEN is None or TELEGRAM_CHAT_ID is None:
        return

    try:
        message = (
            f"⚠️ Signal skipped: {ticker} {market}\n"
            f"Reason: {reason}"
        )

        # Send via Telegram
        bot = Bot(token=TELEGRAM_BOT_TOKEN)
        await bot.send_message(chat_id=TELEGRAM_CHAT_ID, text=message)

    except Exception as e:
        # Log error to stderr but don't raise
        print(f"Error sending Telegram signal skipped notification: {e}", file=sys.stderr)
