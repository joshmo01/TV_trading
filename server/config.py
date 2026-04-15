"""
Configuration module for TradingView webhook paper trading system.
Loads settings from .env file using python-dotenv.
"""

from dotenv import load_dotenv, find_dotenv
import os

# Load environment variables from .env file
load_dotenv(find_dotenv(raise_error_if_not_found=False))

# Webhook and messaging settings
WEBHOOK_SECRET = os.getenv("WEBHOOK_SECRET")
TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN")
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID")

# Portfolio settings
def _safe_float(env_var, default):
    """Safely convert environment variable to float."""
    try:
        return float(os.getenv(env_var, default))
    except ValueError:
        return default

US_STARTING_CAPITAL = _safe_float("US_STARTING_CAPITAL", 100000.0)
IN_STARTING_CAPITAL = _safe_float("IN_STARTING_CAPITAL", 500000.0)
POSITION_SIZE_PCT = _safe_float("POSITION_SIZE_PCT", 0.05)
if not (0 < POSITION_SIZE_PCT <= 1.0):
    POSITION_SIZE_PCT = 0.05  # silently reset to default if invalid

# Database settings
DATABASE_URL = os.getenv("DATABASE_URL", "sqlite:///./trading.db")


def validate_config():
    """Validate that required secrets are configured."""
    if os.getenv("TESTING") == "1":
        return

    required_secrets = {
        "WEBHOOK_SECRET": WEBHOOK_SECRET,
        "TELEGRAM_BOT_TOKEN": TELEGRAM_BOT_TOKEN,
        "TELEGRAM_CHAT_ID": TELEGRAM_CHAT_ID,
    }

    missing = [key for key, value in required_secrets.items() if value is None]
    if missing:
        raise ValueError(
            f"Missing required configuration: {', '.join(missing)}. "
            f"Please set these environment variables in your .env file."
        )


# Validate configuration on import (unless in test mode)
validate_config()
