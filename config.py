"""
config.py
---------
Central configuration for the trading bot.
All settings are loaded from environment variables via .env file.
Never hardcode API keys or sensitive values here.
"""

import os
import logging
from pathlib import Path
from dotenv import load_dotenv

# Load .env file from project root
env_path = Path(__file__).parent / ".env"
load_dotenv(dotenv_path=env_path)


def _require_env(key: str) -> str:
    """Fetch a required environment variable or raise a clear error."""
    value = os.getenv(key)
    if not value:
        raise EnvironmentError(
            f"Missing required environment variable: '{key}'. "
            f"Please set it in your .env file."
        )
    return value


def _get_bool(key: str, default: bool = False) -> bool:
    """Parse a boolean environment variable."""
    return os.getenv(key, str(default)).lower() in ("true", "1", "yes")


def _get_float(key: str, default: float = 0.0) -> float:
    """Parse a float environment variable."""
    try:
        return float(os.getenv(key, str(default)))
    except ValueError:
        raise EnvironmentError(f"Environment variable '{key}' must be a valid float.")


def _get_int(key: str, default: int = 0) -> int:
    """Parse an integer environment variable."""
    try:
        return int(os.getenv(key, str(default)))
    except ValueError:
        raise EnvironmentError(f"Environment variable '{key}' must be a valid integer.")


# ─── Exchange Credentials ────────────────────────────────────────────────────
# NOTE: NEVER put actual keys in this file. They must come from .env only.
API_KEY: str = _require_env("BINANCE_API_KEY")
API_SECRET: str = _require_env("BINANCE_API_SECRET")

# ─── Trading Mode ─────────────────────────────────────────────────────────────
# DRY_RUN=True  → simulate trades, no real orders placed
# DRY_RUN=False → live trading, REAL money at risk
DRY_RUN: bool = _get_bool("DRY_RUN", default=True)

# Use Binance Testnet instead of production (safe for live order testing)
USE_TESTNET: bool = _get_bool("USE_TESTNET", default=False)

# ─── Trading Parameters ───────────────────────────────────────────────────────
# Single symbol (kept for backwards compat) — SYMBOLS list takes priority
SYMBOL: str = os.getenv("SYMBOL", "BTC/USDT")
TIMEFRAME: str = os.getenv("TIMEFRAME", "1h")          # Candle timeframe
OHLCV_LIMIT: int = _get_int("OHLCV_LIMIT", 300)        # Candles to fetch

# ─── Multi-Symbol ─────────────────────────────────────────────────────────────
# Comma-separated list in SYMBOLS env var, falling back to SYMBOL single value.
_raw_symbols = os.getenv("SYMBOLS", "").strip()
SYMBOLS: list = (
    [s.strip() for s in _raw_symbols.split(",") if s.strip()]
    if _raw_symbols
    else [SYMBOL]
)

# Max simultaneous open positions across all symbols (set 1 for tiny capital)
MAX_OPEN_POSITIONS: int = _get_int("MAX_OPEN_POSITIONS", 1)

# Minimum trade notional in USDT — skip orders smaller than this
# Binance spot minimum is typically $5 USDT
MIN_TRADE_NOTIONAL: float = _get_float("MIN_TRADE_NOTIONAL", 6.0)

# ─── Strategy Parameters ─────────────────────────────────────────────────────
EMA_FAST: int = _get_int("EMA_FAST", 50)               # Fast EMA period
EMA_SLOW: int = _get_int("EMA_SLOW", 200)              # Slow EMA period
RSI_PERIOD: int = _get_int("RSI_PERIOD", 14)           # RSI period

# Buy zone: RSI must be between these values
RSI_BUY_LOW: float = _get_float("RSI_BUY_LOW", 30.0)
RSI_BUY_HIGH: float = _get_float("RSI_BUY_HIGH", 50.0)

# Sell zone: RSI must be between these values
RSI_SELL_LOW: float = _get_float("RSI_SELL_LOW", 50.0)
RSI_SELL_HIGH: float = _get_float("RSI_SELL_HIGH", 70.0)

# ─── Risk Management ─────────────────────────────────────────────────────────
RISK_PER_TRADE: float = _get_float("RISK_PER_TRADE", 0.01)   # 1% risk per trade
RISK_REWARD_RATIO: float = _get_float("RISK_REWARD_RATIO", 2.0)  # TP = 2× SL distance
STOP_LOSS_PCT: float = _get_float("STOP_LOSS_PCT", 0.02)     # Default SL = 2%

# Volatility protection: skip trading if price range > this % in last N candles
MAX_VOLATILITY_PCT: float = _get_float("MAX_VOLATILITY_PCT", 0.05)  # 5%
VOLATILITY_WINDOW: int = _get_int("VOLATILITY_WINDOW", 10)

# ─── Order Settings ───────────────────────────────────────────────────────────
ORDER_TYPE: str = os.getenv("ORDER_TYPE", "market")    # "market" or "limit"
# Limit order price offset from current price (e.g., 0.001 = 0.1%)
LIMIT_ORDER_OFFSET: float = _get_float("LIMIT_ORDER_OFFSET", 0.001)

# ─── Loop & Rate Limiting ────────────────────────────────────────────────────
LOOP_INTERVAL_SECONDS: int = _get_int("LOOP_INTERVAL_SECONDS", 60)  # How often to run
MAX_RETRIES: int = _get_int("MAX_RETRIES", 3)          # Retries for API calls
RETRY_DELAY_SECONDS: int = _get_int("RETRY_DELAY_SECONDS", 5)

# ─── Logging ─────────────────────────────────────────────────────────────────
LOG_LEVEL: str = os.getenv("LOG_LEVEL", "INFO").upper()
LOG_FILE: str = os.getenv("LOG_FILE", "bot.log")

# ─── Backtesting ─────────────────────────────────────────────────────────────
BACKTEST_MODE: bool = _get_bool("BACKTEST_MODE", default=False)
BACKTEST_START: str = os.getenv("BACKTEST_START", "2024-01-01")
BACKTEST_END: str = os.getenv("BACKTEST_END", "2024-12-31")
INITIAL_CAPITAL: float = _get_float("INITIAL_CAPITAL", 1000.0)

# ─── Validation ───────────────────────────────────────────────────────────────
VALID_TIMEFRAMES = {"1m", "3m", "5m", "15m", "30m", "1h", "2h", "4h", "6h", "8h", "12h", "1d", "3d", "1w"}
VALID_ORDER_TYPES = {"market", "limit"}

if TIMEFRAME not in VALID_TIMEFRAMES:
    raise ValueError(f"Invalid TIMEFRAME '{TIMEFRAME}'. Valid options: {VALID_TIMEFRAMES}")

if ORDER_TYPE not in VALID_ORDER_TYPES:
    raise ValueError(f"Invalid ORDER_TYPE '{ORDER_TYPE}'. Valid options: {VALID_ORDER_TYPES}")

if not 0 < RISK_PER_TRADE <= 0.05:
    raise ValueError(f"RISK_PER_TRADE must be between 0 and 5% (0.05). Got: {RISK_PER_TRADE}")

if RISK_REWARD_RATIO < 1.0:
    raise ValueError(f"RISK_REWARD_RATIO must be >= 1.0. Got: {RISK_REWARD_RATIO}")

# ─── Summary (printed on import) ─────────────────────────────────────────────
def print_config_summary() -> None:
    """Print a safe summary of the current configuration (no secrets)."""
    mode_str = "🔴 LIVE TRADING" if not DRY_RUN else "🟡 DRY RUN (Simulation)"
    testnet_str = " [TESTNET]" if USE_TESTNET else ""
    print(f"\n{'='*55}")
    print(f"  Binance Trading Bot - Configuration")
    print(f"{'='*55}")
    print(f"  Mode        : {mode_str}{testnet_str}")
    print(f"  Symbols     : {', '.join(SYMBOLS)}")
    print(f"  Max Positions: {MAX_OPEN_POSITIONS}")
    print(f"  Min Notional: ${MIN_TRADE_NOTIONAL:.1f} USDT")
    print(f"  Timeframe   : {TIMEFRAME}")
    print(f"  Order Type  : {ORDER_TYPE}")
    print(f"  EMA Fast/Slow: {EMA_FAST}/{EMA_SLOW}")
    print(f"  RSI Period  : {RSI_PERIOD}")
    print(f"  Risk/Trade  : {RISK_PER_TRADE*100:.1f}%")
    print(f"  SL Default  : {STOP_LOSS_PCT*100:.1f}%  |  R:R = 1:{RISK_REWARD_RATIO}")
    print(f"  Log File    : {LOG_FILE}")
    print(f"{'='*55}\n")
