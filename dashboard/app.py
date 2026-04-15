"""
Streamlit dashboard for TradingView paper trading system.
Displays portfolio summary, open positions, trade history, and signal log.
"""

import os
import sys
import sqlite3
from pathlib import Path
from datetime import datetime

# Set TESTING mode before importing server modules
os.environ["TESTING"] = "1"

import streamlit as st
import pandas as pd
from server.config import DATABASE_URL

# Configure Streamlit
st.set_page_config(page_title="Trading Dashboard", layout="wide")
st.title("Paper Trading Dashboard")

# Extract database path from DATABASE_URL (strip sqlite:/// prefix)
def get_db_path():
    """Extract the file path from DATABASE_URL."""
    if DATABASE_URL.startswith("sqlite:///"):
        return DATABASE_URL.replace("sqlite:///", "")
    return DATABASE_URL


DB_PATH = get_db_path()


def get_db_connection():
    """Create a connection to the SQLite database."""
    try:
        conn = sqlite3.connect(DB_PATH)
        conn.row_factory = sqlite3.Row
        return conn
    except sqlite3.OperationalError:
        return None


def check_database_exists():
    """Check if database exists and has data."""
    conn = get_db_connection()
    if conn is None:
        return False
    try:
        cursor = conn.cursor()
        cursor.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='trades';")
        exists = cursor.fetchone() is not None
        conn.close()
        return exists
    except sqlite3.OperationalError:
        return False


def load_portfolio_summary():
    """Load the most recent portfolio snapshot for each market."""
    conn = get_db_connection()
    if conn is None:
        return None

    try:
        query = """
        SELECT market, cash, equity, total_value, snapped_at
        FROM portfolio_snapshots
        WHERE (market, snapped_at) IN (
            SELECT market, MAX(snapped_at)
            FROM portfolio_snapshots
            GROUP BY market
        )
        ORDER BY market;
        """
        df = pd.read_sql_query(query, conn)
        conn.close()
        return df if not df.empty else None
    except sqlite3.OperationalError:
        return None


def load_open_positions():
    """Load all open trades."""
    conn = get_db_connection()
    if conn is None:
        return None

    try:
        query = """
        SELECT
            ticker,
            market,
            entry_price,
            quantity,
            (entry_price * quantity) as allocated_value,
            opened_at
        FROM trades
        WHERE status = 'open'
        ORDER BY opened_at DESC;
        """
        df = pd.read_sql_query(query, conn)
        conn.close()

        if df.empty:
            return None

        # Format columns
        df['entry_price'] = df['entry_price'].apply(lambda x: f"${x:.2f}")
        df['allocated_value'] = df['allocated_value'].apply(lambda x: f"${x:.2f}")
        df['opened_at'] = pd.to_datetime(df['opened_at']).dt.strftime('%Y-%m-%d %H:%M:%S')

        return df
    except sqlite3.OperationalError:
        return None


def load_trade_history():
    """Load all closed trades."""
    conn = get_db_connection()
    if conn is None:
        return None

    try:
        query = """
        SELECT
            ticker,
            market,
            action,
            entry_price,
            exit_price,
            quantity,
            realized_pnl,
            closed_at
        FROM trades
        WHERE status = 'closed'
        ORDER BY closed_at DESC;
        """
        df = pd.read_sql_query(query, conn)
        conn.close()

        if df.empty:
            return None

        # Format columns
        df['entry_price'] = df['entry_price'].apply(lambda x: f"${x:.2f}")
        df['exit_price'] = df['exit_price'].apply(lambda x: f"${x:.2f}" if x else "N/A")
        df['realized_pnl'] = df['realized_pnl'].apply(lambda x: f"${x:.2f}" if x else "N/A")
        df['closed_at'] = pd.to_datetime(df['closed_at']).dt.strftime('%Y-%m-%d %H:%M:%S')

        return df
    except sqlite3.OperationalError:
        return None


def load_signal_log():
    """Load the last 100 signals, newest first."""
    conn = get_db_connection()
    if conn is None:
        return None

    try:
        query = """
        SELECT
            timestamp,
            ticker,
            market,
            action,
            price,
            strategy
        FROM signals
        ORDER BY timestamp DESC
        LIMIT 100;
        """
        df = pd.read_sql_query(query, conn)
        conn.close()

        if df.empty:
            return None

        # Format columns
        df['price'] = df['price'].apply(lambda x: f"${x:.2f}")
        df['timestamp'] = pd.to_datetime(df['timestamp']).dt.strftime('%Y-%m-%d %H:%M:%S')

        return df
    except sqlite3.OperationalError:
        return None


def format_currency(value, market):
    """Format currency based on market."""
    if market == "US":
        return f"${value:,.2f}"
    else:  # "IN"
        return f"₹{value:,.2f}"


# Check if database exists
if not check_database_exists():
    st.warning("No data yet. The database will be populated once trades are executed.")
    st.stop()

# Create tabs
tab1, tab2, tab3, tab4 = st.tabs(
    ["Portfolio Summary", "Open Positions", "Trade History", "Signal Log"]
)

# Tab 1: Portfolio Summary
with tab1:
    col1, col2 = st.columns(2)

    portfolio_data = load_portfolio_summary()

    if portfolio_data is None or portfolio_data.empty:
        st.info("No portfolio data available yet.")
    else:
        for idx, row in portfolio_data.iterrows():
            market = row['market']
            cash = row['cash']
            equity = row['equity']
            total_value = row['total_value']

            # Calculate unrealized P&L
            # We'll estimate based on equity - assume it started at some initial value
            # For now, we'll show equity as a proxy

            if market == "US":
                with col1:
                    st.subheader(f"US Portfolio")
                    st.metric("Cash", format_currency(cash, "US"))
                    st.metric("Equity", format_currency(equity, "US"))
                    st.metric("Total Value", format_currency(total_value, "US"))
            else:  # "IN"
                with col2:
                    st.subheader(f"IN Portfolio")
                    st.metric("Cash", format_currency(cash, "IN"))
                    st.metric("Equity", format_currency(equity, "IN"))
                    st.metric("Total Value", format_currency(total_value, "IN"))

    # Refresh button
    if st.button("Refresh Portfolio Data", key="portfolio_refresh"):
        st.rerun()

# Tab 2: Open Positions
with tab2:
    open_positions = load_open_positions()

    if open_positions is None or open_positions.empty:
        st.info("No open positions.")
    else:
        st.dataframe(
            open_positions,
            use_container_width=True,
            hide_index=True,
        )

    if st.button("Refresh Open Positions", key="positions_refresh"):
        st.rerun()

# Tab 3: Trade History
with tab3:
    trade_history = load_trade_history()

    if trade_history is None or trade_history.empty:
        st.info("No closed trades yet.")
    else:
        st.dataframe(
            trade_history,
            use_container_width=True,
            hide_index=True,
        )

    if st.button("Refresh Trade History", key="history_refresh"):
        st.rerun()

# Tab 4: Signal Log
with tab4:
    signal_log = load_signal_log()

    if signal_log is None or signal_log.empty:
        st.info("No signals logged yet.")
    else:
        st.dataframe(
            signal_log,
            use_container_width=True,
            hide_index=True,
        )

    if st.button("Refresh Signal Log", key="signals_refresh"):
        st.rerun()
