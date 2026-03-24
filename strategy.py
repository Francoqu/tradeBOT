"""
strategy.py
-----------
Implements the EMA50/EMA200 + RSI(14) trading strategy.
Evaluates market signals and returns a buy, sell, or hold decision.
"""

import logging
from typing import Literal, Optional
from dataclasses import dataclass

import pandas as pd
import numpy as np
import ta

import config

logger = logging.getLogger(__name__)

Signal = Literal["BUY", "SELL", "HOLD"]


@dataclass(frozen=True)
class StrategyResult:
    """
    Immutable result object returned by the strategy evaluation.

    Attributes
    ----------
    signal      : 'BUY', 'SELL', or 'HOLD'
    price       : Current close price used for the decision
    ema_fast    : EMA50 value at last candle
    ema_slow    : EMA200 value at last candle
    rsi         : RSI(14) value at last candle
    reason      : Human-readable explanation of the decision
    high_volatility: True if volatility filter triggered
    """
    signal: Signal
    price: float
    ema_fast: float
    ema_slow: float
    rsi: float
    reason: str
    high_volatility: bool = False


def _compute_indicators(df: pd.DataFrame) -> pd.DataFrame:
    """
    Compute EMA(fast), EMA(slow), and RSI(period) indicators on the DataFrame.
    The `ta` library is used for accurate, tested implementations.

    Parameters
    ----------
    df : OHLCV DataFrame with at least a 'close' column

    Returns
    -------
    DataFrame with added columns: ema_fast, ema_slow, rsi
    """
    # EMA (Exponential Moving Average)
    df["ema_fast"] = ta.trend.EMAIndicator(
        close=df["close"], window=config.EMA_FAST, fillna=False
    ).ema_indicator()

    df["ema_slow"] = ta.trend.EMAIndicator(
        close=df["close"], window=config.EMA_SLOW, fillna=False
    ).ema_indicator()

    # RSI (Relative Strength Index)
    df["rsi"] = ta.momentum.RSIIndicator(
        close=df["close"], window=config.RSI_PERIOD, fillna=False
    ).rsi()

    return df


def _check_volatility(df: pd.DataFrame, window: int, max_pct: float) -> bool:
    """
    Check if the market is experiencing extreme volatility over the last `window` candles.
    Volatility is measured as the (high - low) / low percentage range.

    Returns True if volatility exceeds the max threshold.
    """
    recent = df.tail(window)
    if len(recent) < window:
        return False

    high_max = recent["high"].max()
    low_min = recent["low"].min()

    if low_min == 0:
        return False

    volatility = (high_max - low_min) / low_min
    is_high = volatility > max_pct

    if is_high:
        logger.warning(
            "High volatility detected: %.2f%% range over last %d candles (max allowed: %.2f%%).",
            volatility * 100, window, max_pct * 100,
        )

    return is_high


def evaluate(df: pd.DataFrame) -> Optional[StrategyResult]:
    """
    Evaluate the trading strategy against the most recent candle.

    Parameters
    ----------
    df : OHLCV DataFrame (already fetched from data_fetcher)

    Returns
    -------
    StrategyResult with the current signal and indicator values,
    or None if indicators cannot be computed (insufficient data).
    """
    # ── Minimum data check ────────────────────────────────────────────────
    min_required = max(config.EMA_SLOW, config.RSI_PERIOD) + 10
    if len(df) < min_required:
        logger.error(
            "Insufficient data for strategy: %d rows, need at least %d.",
            len(df), min_required,
        )
        return None

    # ── Compute indicators ────────────────────────────────────────────────
    try:
        df = _compute_indicators(df.copy())
    except Exception as exc:
        logger.exception("Error computing indicators: %s", exc)
        return None

    # ── Extract latest values ─────────────────────────────────────────────
    last = df.iloc[-1]
    ema_fast = last.get("ema_fast")
    ema_slow = last.get("ema_slow")
    rsi = last.get("rsi")
    price = last.get("close")

    # ── Validate all values are computable (no NaN) ───────────────────────
    for name, val in [("price", price), ("ema_fast", ema_fast), ("ema_slow", ema_slow), ("rsi", rsi)]:
        if val is None or (isinstance(val, float) and np.isnan(val)):
            logger.warning("Indicator '%s' is NaN. Not enough history yet.", name)
            return None

    logger.info(
        "Indicators | close=%.4f | EMA%d=%.4f | EMA%d=%.4f | RSI=%.2f",
        price, config.EMA_FAST, ema_fast, config.EMA_SLOW, ema_slow, rsi,
    )

    # ── Volatility protection ─────────────────────────────────────────────
    high_vol = _check_volatility(df, config.VOLATILITY_WINDOW, config.MAX_VOLATILITY_PCT)
    if high_vol:
        return StrategyResult(
            signal="HOLD",
            price=float(price),
            ema_fast=float(ema_fast),
            ema_slow=float(ema_slow),
            rsi=float(rsi),
            reason="⚠️  High volatility detected — skipping signal.",
            high_volatility=True,
        )

    # ── Signal logic ──────────────────────────────────────────────────────
    bullish_trend = ema_fast > ema_slow                                        # EMA50 > EMA200
    bearish_trend = ema_fast < ema_slow                                        # EMA50 < EMA200
    rsi_buy_zone = config.RSI_BUY_LOW <= rsi <= config.RSI_BUY_HIGH           # RSI 30-50
    rsi_sell_zone = config.RSI_SELL_LOW <= rsi <= config.RSI_SELL_HIGH         # RSI 50-70

    if bullish_trend and rsi_buy_zone:
        signal: Signal = "BUY"
        reason = (
            f"📈 BUY: EMA{config.EMA_FAST}({ema_fast:.2f}) > EMA{config.EMA_SLOW}({ema_slow:.2f}) "
            f"[bullish] | RSI={rsi:.1f} in buy zone [{config.RSI_BUY_LOW}-{config.RSI_BUY_HIGH}]"
        )
    elif bearish_trend and rsi_sell_zone:
        signal = "SELL"
        reason = (
            f"📉 SELL: EMA{config.EMA_FAST}({ema_fast:.2f}) < EMA{config.EMA_SLOW}({ema_slow:.2f}) "
            f"[bearish] | RSI={rsi:.1f} in sell zone [{config.RSI_SELL_LOW}-{config.RSI_SELL_HIGH}]"
        )
    else:
        signal = "HOLD"
        trend_str = "bullish" if bullish_trend else "bearish" if bearish_trend else "neutral"
        reason = (
            f"⏸️  HOLD: Trend={trend_str} | RSI={rsi:.1f} not in buy/sell zone | "
            f"EMA{config.EMA_FAST}={ema_fast:.2f} | EMA{config.EMA_SLOW}={ema_slow:.2f}"
        )

    logger.info("Strategy signal: %s → %s", signal, reason)

    return StrategyResult(
        signal=signal,
        price=float(price),
        ema_fast=float(ema_fast),
        ema_slow=float(ema_slow),
        rsi=float(rsi),
        reason=reason,
        high_volatility=False,
    )
