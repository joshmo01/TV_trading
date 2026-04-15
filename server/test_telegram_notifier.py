"""
Tests for server/telegram_notifier.py

Run with:
    TESTING=1 python -m pytest server/test_telegram_notifier.py -v
or:
    TESTING=1 python server/test_telegram_notifier.py
"""

import os
import sys
import asyncio

# Ensure TESTING=1 is set before any server imports
os.environ.setdefault("TESTING", "1")

import pytest
from unittest.mock import AsyncMock, patch, MagicMock

from server.database import init_db, get_session, Trade
from server.telegram_notifier import send_trade_notification, send_signal_skipped


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture(autouse=True)
def fresh_db():
    """
    Each test gets a fresh in-memory database.
    """
    import server.database as db_mod

    # Reset engine so init_db() re-creates everything in a new :memory: DB
    db_mod.engine = None
    db_mod.SessionLocal = None
    init_db()

    yield

    # Teardown: close DB after each test
    from server.database import close_db
    close_db()


@pytest.fixture
def mock_bot():
    """Mock the Telegram Bot to avoid real API calls."""
    with patch("server.telegram_notifier.Bot") as mock_bot_class:
        mock_instance = AsyncMock()
        mock_bot_class.return_value = mock_instance
        yield mock_instance


# ---------------------------------------------------------------------------
# Tests for send_trade_notification
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_send_trade_notification_buy_usd(mock_bot):
    """Test BUY notification for USD market."""
    # Create a mock trade object
    trade = MagicMock()
    trade.action = "buy"
    trade.ticker = "QQQ"
    trade.market = "US"
    trade.quantity = 11
    trade.entry_price = 450.00
    trade.exit_price = None
    trade.realized_pnl = None

    portfolio_value = 100050.00
    currency = "$"

    # Patch TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID
    with patch("server.telegram_notifier.TELEGRAM_BOT_TOKEN", "test_token"):
        with patch("server.telegram_notifier.TELEGRAM_CHAT_ID", "test_chat_id"):
            await send_trade_notification(trade, portfolio_value, currency)

    # Verify Bot was instantiated with correct token
    from server.telegram_notifier import Bot
    Bot.assert_called_once_with(token="test_token")

    # Verify send_message was called
    mock_bot.send_message.assert_called_once()
    call_args = mock_bot.send_message.call_args

    # Check that message contains expected content
    message = call_args[1]["text"]
    assert "🟢 BUY QQQ @ $450.00" in message
    assert "📦 11 shares | $4,950.00 allocated" in message
    assert "💼 US Portfolio: $100,050.00 total" in message
    assert call_args[1]["chat_id"] == "test_chat_id"


@pytest.mark.asyncio
async def test_send_trade_notification_sell_inr(mock_bot):
    """Test SELL notification for INR market."""
    # Create a mock trade object
    trade = MagicMock()
    trade.action = "sell"
    trade.ticker = "RELIANCE"
    trade.market = "IN"
    trade.quantity = 100
    trade.entry_price = 2800.00
    trade.exit_price = 2850.00
    trade.realized_pnl = 5000.00  # (2850 - 2800) * 100

    portfolio_value = 502000.00
    currency = "₹"

    # Patch TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID
    with patch("server.telegram_notifier.TELEGRAM_BOT_TOKEN", "test_token"):
        with patch("server.telegram_notifier.TELEGRAM_CHAT_ID", "test_chat_id"):
            await send_trade_notification(trade, portfolio_value, currency)

    # Verify send_message was called
    mock_bot.send_message.assert_called_once()
    call_args = mock_bot.send_message.call_args

    # Check that message contains expected content
    message = call_args[1]["text"]
    assert "🔴 SELL RELIANCE @ ₹2850.00" in message
    assert "📦 100 shares | P&L: +₹5,000.00" in message
    assert "💼 IN Portfolio: ₹502,000.00 total" in message


@pytest.mark.asyncio
async def test_send_trade_notification_negative_pnl(mock_bot):
    """Test SELL notification with negative P&L."""
    trade = MagicMock()
    trade.action = "sell"
    trade.ticker = "INFY"
    trade.market = "IN"
    trade.quantity = 50
    trade.entry_price = 3000.00
    trade.exit_price = 2900.00
    trade.realized_pnl = -5000.00  # (2900 - 3000) * 50

    portfolio_value = 495000.00
    currency = "₹"

    with patch("server.telegram_notifier.TELEGRAM_BOT_TOKEN", "test_token"):
        with patch("server.telegram_notifier.TELEGRAM_CHAT_ID", "test_chat_id"):
            await send_trade_notification(trade, portfolio_value, currency)

    mock_bot.send_message.assert_called_once()
    call_args = mock_bot.send_message.call_args
    message = call_args[1]["text"]

    assert "🔴 SELL INFY @ ₹2900.00" in message
    assert "P&L: ₹-5,000.00" in message


@pytest.mark.asyncio
async def test_send_trade_notification_not_configured():
    """Test that notification is skipped when tokens are None."""
    trade = MagicMock()
    trade.action = "buy"
    trade.ticker = "AAPL"

    with patch("server.telegram_notifier.TELEGRAM_BOT_TOKEN", None):
        with patch("server.telegram_notifier.TELEGRAM_CHAT_ID", "test_chat_id"):
            # Should not raise, just return silently
            await send_trade_notification(trade, 100000.0, "$")

    with patch("server.telegram_notifier.TELEGRAM_BOT_TOKEN", "test_token"):
        with patch("server.telegram_notifier.TELEGRAM_CHAT_ID", None):
            # Should not raise, just return silently
            await send_trade_notification(trade, 100000.0, "$")


@pytest.mark.asyncio
async def test_send_trade_notification_api_error(mock_bot, capsys):
    """Test that API errors are logged but not propagated."""
    trade = MagicMock()
    trade.action = "buy"
    trade.ticker = "MSFT"
    trade.market = "US"
    trade.quantity = 5
    trade.entry_price = 400.00

    # Make send_message raise an exception
    mock_bot.send_message.side_effect = Exception("API Error")

    with patch("server.telegram_notifier.TELEGRAM_BOT_TOKEN", "test_token"):
        with patch("server.telegram_notifier.TELEGRAM_CHAT_ID", "test_chat_id"):
            # Should not raise, just log and return
            await send_trade_notification(trade, 100000.0, "$")

    # Check that error was logged to stderr
    captured = capsys.readouterr()
    assert "Error sending Telegram trade notification" in captured.err
    assert "API Error" in captured.err


# ---------------------------------------------------------------------------
# Tests for send_signal_skipped
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_send_signal_skipped(mock_bot):
    """Test signal skipped notification."""
    with patch("server.telegram_notifier.TELEGRAM_BOT_TOKEN", "test_token"):
        with patch("server.telegram_notifier.TELEGRAM_CHAT_ID", "test_chat_id"):
            await send_signal_skipped("QQQ", "US", "duplicate: position already open")

    # Verify send_message was called
    mock_bot.send_message.assert_called_once()
    call_args = mock_bot.send_message.call_args

    # Check that message contains expected content
    message = call_args[1]["text"]
    assert "⚠️ Signal skipped: QQQ US" in message
    assert "Reason: duplicate: position already open" in message
    assert call_args[1]["chat_id"] == "test_chat_id"


@pytest.mark.asyncio
async def test_send_signal_skipped_insufficient_funds(mock_bot):
    """Test signal skipped notification with insufficient funds reason."""
    with patch("server.telegram_notifier.TELEGRAM_BOT_TOKEN", "test_token"):
        with patch("server.telegram_notifier.TELEGRAM_CHAT_ID", "test_chat_id"):
            await send_signal_skipped("RELIANCE", "IN", "insufficient funds")

    mock_bot.send_message.assert_called_once()
    call_args = mock_bot.send_message.call_args
    message = call_args[1]["text"]

    assert "⚠️ Signal skipped: RELIANCE IN" in message
    assert "Reason: insufficient funds" in message


@pytest.mark.asyncio
async def test_send_signal_skipped_not_configured():
    """Test that signal skipped notification is skipped when tokens are None."""
    with patch("server.telegram_notifier.TELEGRAM_BOT_TOKEN", None):
        with patch("server.telegram_notifier.TELEGRAM_CHAT_ID", "test_chat_id"):
            # Should not raise, just return silently
            await send_signal_skipped("QQQ", "US", "duplicate: position already open")

    with patch("server.telegram_notifier.TELEGRAM_BOT_TOKEN", "test_token"):
        with patch("server.telegram_notifier.TELEGRAM_CHAT_ID", None):
            # Should not raise, just return silently
            await send_signal_skipped("QQQ", "US", "duplicate: position already open")


@pytest.mark.asyncio
async def test_send_signal_skipped_api_error(mock_bot, capsys):
    """Test that API errors are logged but not propagated."""
    # Make send_message raise an exception
    mock_bot.send_message.side_effect = Exception("API Error")

    with patch("server.telegram_notifier.TELEGRAM_BOT_TOKEN", "test_token"):
        with patch("server.telegram_notifier.TELEGRAM_CHAT_ID", "test_chat_id"):
            # Should not raise, just log and return
            await send_signal_skipped("MSFT", "US", "test reason")

    # Check that error was logged to stderr
    captured = capsys.readouterr()
    assert "Error sending Telegram signal skipped notification" in captured.err
    assert "API Error" in captured.err


# ---------------------------------------------------------------------------
# Message format validation tests
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_buy_message_format_precision(mock_bot):
    """Test that BUY message formats numbers correctly."""
    trade = MagicMock()
    trade.action = "buy"
    trade.ticker = "TSLA"
    trade.market = "US"
    trade.quantity = 3
    trade.entry_price = 250.75

    with patch("server.telegram_notifier.TELEGRAM_BOT_TOKEN", "test_token"):
        with patch("server.telegram_notifier.TELEGRAM_CHAT_ID", "test_chat_id"):
            await send_trade_notification(trade, 100752.25, "$")

    call_args = mock_bot.send_message.call_args
    message = call_args[1]["text"]

    # Verify formatting: entry price with 2 decimals, quantity as int, allocated with 2 decimals
    assert "$250.75" in message  # entry_price with 2 decimals
    assert "3 shares" in message  # quantity as int
    assert "$752.25 allocated" in message  # quantity * entry_price


@pytest.mark.asyncio
async def test_sell_message_format_precision(mock_bot):
    """Test that SELL message formats numbers correctly."""
    trade = MagicMock()
    trade.action = "sell"
    trade.ticker = "GOOGL"
    trade.market = "US"
    trade.quantity = 2
    trade.entry_price = 150.00
    trade.exit_price = 155.50
    trade.realized_pnl = 11.00  # (155.50 - 150.00) * 2

    with patch("server.telegram_notifier.TELEGRAM_BOT_TOKEN", "test_token"):
        with patch("server.telegram_notifier.TELEGRAM_CHAT_ID", "test_chat_id"):
            await send_trade_notification(trade, 100311.00, "$")

    call_args = mock_bot.send_message.call_args
    message = call_args[1]["text"]

    assert "$155.50" in message  # exit_price with 2 decimals
    assert "2 shares" in message  # quantity as int
    assert "+$11.00" in message  # positive P&L with +
