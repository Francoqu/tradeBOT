"""
risk_manager.py
---------------
Handles all risk management calculations:
  - Position sizing (risk % of capital)
  - Stop loss (dynamic, ATR-based with fallback)
  - Take profit (Risk:Reward ratio)
  - Balance verification before trading
"""

import logging
from dataclasses import dataclass
from typing import Optional

import pandas as pd
import numpy as np
import ta

import config

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class RiskParams:
    """
    Immutable risk parameters calculated for a potential trade.

    Attributes
    ----------
    position_size   : Number of base asset units to buy/sell
    stop_loss_price : Price at which to cut the loss
    take_profit_price: Price at which to take the profit
    risk_amount_usd : Capital at risk in quote currency
    entry_price     : Expected entry price
    """
    position_size: float
    stop_loss_price: float
    take_profit_price: float
    risk_amount_usd: float
    entry_price: float


def _compute_atr(df: pd.DataFrame, window: int = 14) -> Optional[float]:
    """
    Compute Average True Range (ATR) for dynamic stop loss.

    Parameters
    ----------
    df     : OHLCV DataFrame
    window : ATR period (default 14)

    Returns
    -------
    Latest ATR value, or None if computation fails.
    """
    try:
        atr_series = ta.volatility.AverageTrueRange(
            high=df["high"],
            low=df["low"],
            close=df["close"],
            window=window,
            fillna=False,
        ).average_true_range()

        latest_atr = atr_series.iloc[-1]
        if pd.isna(latest_atr) or latest_atr <= 0:
            return None

        return float(latest_atr)
    except Exception as exc:
        logger.warning("Failed to compute ATR: %s", exc)
        return None


def calculate(
    df: pd.DataFrame,
    available_balance: float,
    entry_price: float,
    side: str,  # "buy" or "sell"
) -> Optional[RiskParams]:
    """
    Calculate position size, stop loss, and take profit for a trade.

    Uses ATR-based dynamic stop loss where possible.
    Falls back to a fixed percentage stop loss if ATR unavailable.

    Parameters
    ----------
    df                : OHLCV DataFrame (for ATR computation)
    available_balance : Quote currency balance available (e.g., USDT)
    entry_price       : Expected entry price
    side              : 'buy' or 'sell'

    Returns
    -------
    RiskParams or None if parameters are invalid / insufficient balance.
    """
    # ── Validate inputs ────────────────────────────────────────────────────
    if available_balance <= 0:
        logger.error("Cannot calculate risk: zero or negative balance (%.4f).", available_balance)
        return None

    if entry_price <= 0:
        logger.error("Cannot calculate risk: invalid entry price (%.4f).", entry_price)
        return None

    if side not in ("buy", "sell"):
        logger.error("Invalid trade side: '%s'. Must be 'buy' or 'sell'.", side)
        return None

    # ── Risk amount in quote currency ─────────────────────────────────────
    risk_amount = available_balance * config.RISK_PER_TRADE
    logger.info(
        "Risk calculation: balance=%.2f | risk_pct=%.1f%% | risk_amount=%.4f",
        available_balance, config.RISK_PER_TRADE * 100, risk_amount,
    )

    # ── Dynamic stop loss via ATR (preferred) ─────────────────────────────
    atr = _compute_atr(df)
    if atr is not None:
        sl_distance = atr * 1.5    # 1.5× ATR for the stop loss distance
        sl_pct = sl_distance / entry_price
        logger.info("Using ATR-based SL: ATR=%.4f | SL distance=%.4f (%.2f%%)", atr, sl_distance, sl_pct * 100)
    else:
        # Fallback: fixed percentage stop loss
        sl_pct = config.STOP_LOSS_PCT
        sl_distance = entry_price * sl_pct
        logger.info("Using fixed SL: %.2f%% | SL distance=%.4f", sl_pct * 100, sl_distance)

    # ── Stop loss and take profit prices ──────────────────────────────────
    if side == "buy":
        stop_loss_price = entry_price - sl_distance
        take_profit_price = entry_price + (sl_distance * config.RISK_REWARD_RATIO)
    else:  # sell / short
        stop_loss_price = entry_price + sl_distance
        take_profit_price = entry_price - (sl_distance * config.RISK_REWARD_RATIO)

    # ── Position sizing: risk_amount / sl_distance ────────────────────────
    if sl_distance <= 0:
        logger.error("Stop loss distance is zero; cannot compute position size.")
        return None

    position_size = risk_amount / sl_distance

    # ── Safety cap: position size must not exceed 95% of available balance ─
    max_position_value = available_balance * 0.95
    if position_size * entry_price > max_position_value:
        position_size = max_position_value / entry_price
        logger.warning(
            "Position size capped at 95%% of balance. Adjusted to %.6f units.",
            position_size,
        )

    # ── Minimum position validation ───────────────────────────────────────
    if position_size <= 0:
        logger.error("Computed position size is zero or negative. Skipping trade.")
        return None

    risk_params = RiskParams(
        position_size=round(position_size, 6),
        stop_loss_price=round(stop_loss_price, 4),
        take_profit_price=round(take_profit_price, 4),
        risk_amount_usd=round(risk_amount, 4),
        entry_price=round(entry_price, 4),
    )

    logger.info(
        "Risk params: size=%.6f | SL=%.4f | TP=%.4f | risk=$%.4f",
        risk_params.position_size,
        risk_params.stop_loss_price,
        risk_params.take_profit_price,
        risk_params.risk_amount_usd,
    )

    return risk_params


def has_sufficient_balance(
    available_balance: float,
    entry_price: float,
    position_size: float,
    min_margin: float = 1.01,  # Require 1% extra margin buffer
) -> bool:
    """
    Verify the available balance is enough to place the trade.

    Parameters
    ----------
    available_balance : Quote currency balance
    entry_price       : Intended entry price
    position_size     : Units of base asset to trade
    min_margin        : Safety multiplier (default: 1.01 = 1% buffer)

    Returns
    -------
    True if sufficient, False otherwise.
    """
    required = entry_price * position_size * min_margin

    if available_balance < required:
        logger.warning(
            "Insufficient balance: need %.4f (with 1%% margin), have %.4f.",
            required, available_balance,
        )
        return False

    logger.info("Balance sufficient: %.4f >= %.4f required.", available_balance, required)
    return True
