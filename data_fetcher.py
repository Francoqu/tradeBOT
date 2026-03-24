"""
data_fetcher.py
---------------
Fetches OHLCV market data from Binance via ccxt.
Handles rate limiting, retries, and data validation.
"""

import time
import logging
from typing import Optional

import ccxt
import pandas as pd

import config

logger = logging.getLogger(__name__)


def _build_exchange() -> ccxt.binance:
    """
    Build and return a configured ccxt Binance exchange instance.
    Supports testnet mode via config flag.
    """
    exchange_config = {
        "apiKey": config.API_KEY,
        "secret": config.API_SECRET,
        "enableRateLimit": True,       # Built-in ccxt rate-limit handling
        "options": {
            "defaultType": "spot",     # Spot market (change to 'future' for futures)
            "adjustForTimeDifference": True,
            "recvWindow": 10000,       # Allow 10s window to compensate for clock drift
        },
    }

    exchange = ccxt.binance(exchange_config)

    if config.USE_TESTNET:
        exchange.set_sandbox_mode(True)
        logger.info("Exchange configured in TESTNET mode.")
    else:
        logger.info("Exchange configured in PRODUCTION mode.")

    # Sync local clock offset with Binance server time.
    # This fixes the "Timestamp 1000ms ahead" error when the local clock drifts.
    try:
        exchange.load_time_difference()
        logger.info("Clock synced with Binance server. Offset: %dms", exchange.options.get("timeDifference", 0))
    except Exception as exc:
        logger.warning("Could not sync clock with Binance: %s (continuing anyway)", exc)

    return exchange


# Singleton exchange instance (shared across the app)
try:
    exchange: ccxt.binance = _build_exchange()
except Exception as exc:
    logger.critical("Failed to initialize exchange: %s", exc)
    raise


def fetch_ohlcv(
    symbol: str = config.SYMBOL,
    timeframe: str = config.TIMEFRAME,
    limit: int = config.OHLCV_LIMIT,
) -> Optional[pd.DataFrame]:
    """
    Fetch OHLCV candlestick data from Binance.

    Parameters
    ----------
    symbol    : Trading pair string, e.g. 'BTC/USDT'
    timeframe : Candle timeframe, e.g. '1h', '5m'
    limit     : Number of candles to retrieve

    Returns
    -------
    pd.DataFrame with columns: timestamp, open, high, low, close, volume
    Returns None if data is unavailable or invalid.
    """
    for attempt in range(1, config.MAX_RETRIES + 1):
        try:
            logger.debug(
                "Fetching OHLCV: symbol=%s | tf=%s | limit=%d (attempt %d/%d)",
                symbol, timeframe, limit, attempt, config.MAX_RETRIES,
            )
            raw = exchange.fetch_ohlcv(symbol, timeframe=timeframe, limit=limit)

            if not raw or len(raw) < limit // 2:
                logger.warning(
                    "Insufficient OHLCV data returned: got %d candles, expected ~%d.",
                    len(raw) if raw else 0, limit,
                )
                return None

            df = pd.DataFrame(
                raw, columns=["timestamp", "open", "high", "low", "close", "volume"]
            )
            df["timestamp"] = pd.to_datetime(df["timestamp"], unit="ms", utc=True)
            df = df.sort_values("timestamp").reset_index(drop=True)

            # Validate no NaN values in critical columns
            critical_cols = ["open", "high", "low", "close", "volume"]
            if df[critical_cols].isnull().any().any():
                logger.warning("OHLCV data contains NaN values. Skipping.")
                return None

            # Validate OHLCV price integrity (high >= low, etc.)
            if (df["high"] < df["low"]).any():
                logger.error("Data integrity error: high < low in some candles.")
                return None

            logger.info(
                "OHLCV fetched successfully: %d candles | latest close=%.4f",
                len(df), df["close"].iloc[-1],
            )
            return df

        except ccxt.NetworkError as exc:
            logger.warning("Network error on attempt %d: %s", attempt, exc)
        except ccxt.RateLimitExceeded as exc:
            wait = config.RETRY_DELAY_SECONDS * attempt
            logger.warning("Rate limit hit. Waiting %ds before retry. %s", wait, exc)
            time.sleep(wait)
        except ccxt.ExchangeNotAvailable as exc:
            logger.error("Exchange unavailable: %s. Retrying in %ds.", exc, config.RETRY_DELAY_SECONDS)
            time.sleep(config.RETRY_DELAY_SECONDS)
        except ccxt.AuthenticationError as exc:
            logger.critical("Authentication failed. Check API key/secret: %s", exc)
            return None   # No point retrying auth errors
        except ccxt.BaseError as exc:
            logger.error("ccxt error on attempt %d: %s", attempt, exc)
        except Exception as exc:
            logger.exception("Unexpected error fetching OHLCV: %s", exc)

        if attempt < config.MAX_RETRIES:
            time.sleep(config.RETRY_DELAY_SECONDS)

    logger.error("All %d attempts to fetch OHLCV failed.", config.MAX_RETRIES)
    return None


def fetch_balance(quote_currency: str = "USDT") -> Optional[float]:
    """
    Fetch the available balance for the given quote currency.

    Returns
    -------
    float: available balance, or None on failure.
    """
    for attempt in range(1, config.MAX_RETRIES + 1):
        try:
            balance_data = exchange.fetch_balance()
            available = balance_data.get("free", {}).get(quote_currency, None)

            if available is None:
                logger.warning("Currency '%s' not found in balance data.", quote_currency)
                return None

            logger.info("Balance fetched: %.4f %s available.", available, quote_currency)
            return float(available)

        except ccxt.AuthenticationError as exc:
            logger.critical("Auth error fetching balance: %s", exc)
            return None
        except ccxt.NetworkError as exc:
            logger.warning("Network error fetching balance (attempt %d): %s", attempt, exc)
        except ccxt.BaseError as exc:
            logger.error("ccxt error fetching balance (attempt %d): %s", attempt, exc)
        except Exception as exc:
            logger.exception("Unexpected error fetching balance: %s", exc)

        time.sleep(config.RETRY_DELAY_SECONDS)

    logger.error("Failed to fetch balance after %d attempts.", config.MAX_RETRIES)
    return None


def fetch_ticker(symbol: str = config.SYMBOL) -> Optional[dict]:
    """
    Fetch the current ticker (last price, bid, ask) for a symbol.

    Returns
    -------
    dict with 'last', 'bid', 'ask' keys, or None on failure.
    """
    try:
        ticker = exchange.fetch_ticker(symbol)
        logger.debug("Ticker for %s: last=%.4f", symbol, ticker.get("last", 0))
        return ticker
    except ccxt.BaseError as exc:
        logger.error("Failed to fetch ticker for %s: %s", symbol, exc)
        return None
    except Exception as exc:
        logger.exception("Unexpected error fetching ticker: %s", exc)
        return None


def fetch_open_orders(symbol: str = config.SYMBOL) -> list:
    """
    Fetch all currently open orders for the given symbol.

    Returns
    -------
    list of open order dicts, or [] on failure/dry-run.
    """
    if config.DRY_RUN:
        return []   # In dry-run, we manage state in memory

    try:
        orders = exchange.fetch_open_orders(symbol)
        logger.debug("Open orders for %s: %d found.", symbol, len(orders))
        return orders
    except ccxt.BaseError as exc:
        logger.error("Failed to fetch open orders: %s", exc)
        return []
    except Exception as exc:
        logger.exception("Unexpected error fetching open orders: %s", exc)
        return []
