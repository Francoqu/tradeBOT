"""
executor.py
-----------
Handles order placement (market or limit) on Binance.
Supports dry-run mode, per-symbol position tracking,
anti-duplicate logic, SL/TP monitoring, and low-capital protection.

KEY CHANGE (multi-symbol):  positions are tracked per symbol in a dict.
"""

import time
import logging
from typing import Optional, Literal
from dataclasses import dataclass, field
from datetime import datetime, timezone

import ccxt

import config
from data_fetcher import exchange
from risk_manager import RiskParams

logger = logging.getLogger(__name__)

Side = Literal["buy", "sell"]


@dataclass
class Position:
    """
    Tracks a single open position for one symbol.

    Attributes
    ----------
    symbol          : e.g. 'BTC/USDT'
    side            : 'buy' or 'sell'
    entry_price     : Actual fill price
    size            : Number of base asset units
    stop_loss       : SL price
    take_profit     : TP price
    order_id        : Exchange order ID (or 'DRY-RUN-xxxx')
    opened_at       : UTC timestamp when position was opened
    """
    symbol: str
    side: Side
    entry_price: float
    size: float
    stop_loss: float
    take_profit: float
    order_id: str
    opened_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))


class Executor:
    """
    Manages orders and open positions across multiple symbols.
    Enforces maximum open position count and minimum notional size.
    """

    def __init__(self) -> None:
        # {symbol: Position}  — one position per symbol max
        self._positions: dict[str, Position] = {}
        self._trade_counter: int = 0

    # ─── State Accessors ──────────────────────────────────────────────────────────

    def has_open_position(self, symbol: str) -> bool:
        return symbol in self._positions

    def get_position(self, symbol: str) -> Optional[Position]:
        return self._positions.get(symbol)

    @property
    def open_count(self) -> int:
        return len(self._positions)

    @property
    def open_positions(self) -> dict[str, Position]:
        return dict(self._positions)

    def can_open_new(self) -> bool:
        """True if we have room for another open position."""
        return self.open_count < config.MAX_OPEN_POSITIONS

    # ─── Position Management ──────────────────────────────────────────────────────

    def open_position(self, symbol: str, side: Side, risk: RiskParams) -> Optional[Position]:
        """
        Place an opening order. Enforces:
          - Single position per symbol
          - Global max open positions cap
          - Minimum notional value (low-capital protection)

        Parameters
        ----------
        symbol : Trading pair
        side   : 'buy' or 'sell'
        risk   : RiskParams from risk_manager

        Returns
        -------
        Position if opened, None otherwise.
        """
        # ── Duplicate prevention ──────────────────────────────────────────
        if self.has_open_position(symbol):
            logger.warning(
                "[%s] Skipped: already have an open %s position.",
                symbol, self._positions[symbol].side,
            )
            return None

        # ── Global position cap ───────────────────────────────────────────
        if not self.can_open_new():
            logger.warning(
                "[%s] Skipped: max open positions reached (%d/%d).",
                symbol, self.open_count, config.MAX_OPEN_POSITIONS,
            )
            print(f"    [{symbol}] {side.upper()} → Skipped (max {config.MAX_OPEN_POSITIONS} positions reached)")
            return None

        # ── Minimum notional check ────────────────────────────────────────
        notional = risk.position_size * risk.entry_price
        if notional < config.MIN_TRADE_NOTIONAL:
            logger.warning(
                "[%s] Trade skipped: notional $%.4f < minimum $%.2f (insufficient capital).",
                symbol, notional, config.MIN_TRADE_NOTIONAL,
            )
            print(f"    [{symbol}] {side.upper()} → Skipped (low balance: ${notional:.2f} < min ${config.MIN_TRADE_NOTIONAL:.2f})")
            return None

        logger.info(
            "[%s] Opening %s | size=%.6f | notional=$%.2f | SL=%.4f | TP=%.4f",
            symbol, side.upper(), risk.position_size, notional,
            risk.stop_loss_price, risk.take_profit_price,
        )

        order = self._place_order(symbol, side, risk.position_size, risk.entry_price)
        if order is None:
            return None

        fill_price = self._confirm_order(order, risk.entry_price, symbol)

        pos = Position(
            symbol=symbol,
            side=side,
            entry_price=fill_price,
            size=risk.position_size,
            stop_loss=risk.stop_loss_price,
            take_profit=risk.take_profit_price,
            order_id=str(order.get("id", "DRY-RUN")),
        )
        self._positions[symbol] = pos

        self._log_trade(
            action="OPEN", symbol=symbol, side=side, price=fill_price,
            size=risk.position_size, sl=risk.stop_loss_price,
            tp=risk.take_profit_price, order_id=pos.order_id,
        )

        import notifier
        notifier.send(
            f"📈 {'[DRY]' if config.DRY_RUN else ''} OPEN {side.upper()} {symbol}\n"
            f"Entry: {fill_price:.4f} | SL: {risk.stop_loss_price:.4f} | TP: {risk.take_profit_price:.4f}"
        )
        return pos

    def close_position(self, symbol: str, current_price: float, reason: str) -> bool:
        """
        Close the open position for `symbol`.

        Parameters
        ----------
        symbol        : Trading pair
        current_price : Current market price
        reason        : Why it's being closed

        Returns
        -------
        True if closed, False if no position existed.
        """
        if not self.has_open_position(symbol):
            return False

        pos = self._positions[symbol]
        close_side: Side = "sell" if pos.side == "buy" else "buy"

        logger.info(
            "[%s] Closing %s position | reason='%s' | entry=%.4f | current=%.4f",
            symbol, pos.side.upper(), reason, pos.entry_price, current_price,
        )

        order = self._place_order(symbol, close_side, pos.size, current_price)
        if order is None:
            return False

        fill_price = self._confirm_order(order, current_price, symbol)
        pnl = self._compute_pnl(pos, fill_price)

        self._log_trade(
            action="CLOSE", symbol=symbol, side=close_side, price=fill_price,
            size=pos.size, order_id=str(order.get("id", "DRY-RUN")),
            pnl=pnl, reason=reason,
        )

        result_emoji = "✅" if pnl >= 0 else "❌"
        print(
            f"\n{'='*50}\n"
            f"  {result_emoji} Trade Closed [{symbol}] | {reason}\n"
            f"  {pos.side.upper()} -> {close_side.upper()} | "
            f"Entry: {pos.entry_price:.4f} | Exit: {fill_price:.4f}\n"
            f"  PnL: {'+'if pnl>=0 else ''}{pnl:.4f} USDT\n"
            f"{'='*50}\n"
        )

        import notifier
        notifier.send(
            f"{result_emoji} {'[DRY]' if config.DRY_RUN else ''} CLOSE {symbol} | {reason}\n"
            f"PnL: {'+'if pnl >= 0 else ''}{pnl:.4f} USDT"
        )

        del self._positions[symbol]
        return True

    def check_sl_tp(self, symbol: str, current_price: float) -> bool:
        """
        Check if SL or TP was hit for the given symbol.
        Closes the position automatically if triggered.
        """
        if not self.has_open_position(symbol):
            return False

        pos = self._positions[symbol]

        if pos.side == "buy":
            if current_price <= pos.stop_loss:
                logger.warning("[%s] Stop Loss triggered @ %.4f", symbol, current_price)
                return self.close_position(symbol, current_price, f"Stop Loss @ {current_price:.4f}")
            if current_price >= pos.take_profit:
                logger.info("[%s] Take Profit triggered @ %.4f", symbol, current_price)
                return self.close_position(symbol, current_price, f"Take Profit @ {current_price:.4f}")
        else:
            if current_price >= pos.stop_loss:
                logger.warning("[%s] Stop Loss triggered @ %.4f", symbol, current_price)
                return self.close_position(symbol, current_price, f"Stop Loss @ {current_price:.4f}")
            if current_price <= pos.take_profit:
                logger.info("[%s] Take Profit triggered @ %.4f", symbol, current_price)
                return self.close_position(symbol, current_price, f"Take Profit @ {current_price:.4f}")
        return False

    # ─── Internal Order Helpers ───────────────────────────────────────────────────

    def _place_order(self, symbol: str, side: Side, amount: float, price: float) -> Optional[dict]:
        """Place a market or limit order. Returns the order dict or None."""
        if config.DRY_RUN:
            return self._dry_run_order(symbol, side, amount, price)

        for attempt in range(1, config.MAX_RETRIES + 1):
            try:
                if config.ORDER_TYPE == "market":
                    order = exchange.create_market_order(symbol, side, amount)
                else:
                    offset = config.LIMIT_ORDER_OFFSET
                    limit_price = price * (1 + offset) if side == "buy" else price * (1 - offset)
                    order = exchange.create_limit_order(symbol, side, amount, round(limit_price, 4))

                logger.info(
                    "[%s] Order placed: id=%s | %s | amount=%.6f | type=%s",
                    symbol, order.get("id"), side.upper(), amount, config.ORDER_TYPE,
                )
                return order

            except ccxt.InsufficientFunds as exc:
                logger.error("[%s] Insufficient funds: %s", symbol, exc)
                return None
            except ccxt.InvalidOrder as exc:
                logger.error("[%s] Invalid order: %s", symbol, exc)
                return None
            except ccxt.NetworkError as exc:
                logger.warning("[%s] Network error (attempt %d): %s", symbol, attempt, exc)
            except ccxt.BaseError as exc:
                logger.error("[%s] Exchange error (attempt %d): %s", symbol, attempt, exc)
            except Exception as exc:
                logger.exception("[%s] Unexpected order error: %s", symbol, exc)
                return None
            time.sleep(config.RETRY_DELAY_SECONDS)

        logger.error("[%s] Failed to place order after %d attempts.", symbol, config.MAX_RETRIES)
        return None

    def _dry_run_order(self, symbol: str, side: Side, amount: float, price: float) -> dict:
        """Simulate an order for dry-run mode."""
        self._trade_counter += 1
        order_id = f"DRY-{self._trade_counter:04d}"
        logger.info("[DRY-RUN][%s] %s %s | size=%.6f @ %.4f | id=%s",
                    symbol, config.ORDER_TYPE.upper(), side.upper(), amount, price, order_id)
        print(f"    🔁 [DRY-RUN] {side.upper()} {amount:.6f} {symbol} @ {price:.4f}")
        return {
            "id": order_id, "symbol": symbol, "side": side,
            "amount": amount, "price": price,
            "status": "closed", "filled": amount, "average": price,
        }

    def _confirm_order(self, order: dict, fallback_price: float, symbol: str) -> float:
        """Wait for and confirm order fill. Returns the actual fill price."""
        if config.DRY_RUN or str(order.get("id", "")).startswith("DRY"):
            return order.get("average", fallback_price) or fallback_price

        order_id = order.get("id")
        for attempt in range(1, config.MAX_RETRIES + 1):
            try:
                time.sleep(1)
                fetched = exchange.fetch_order(order_id, symbol)
                status = fetched.get("status")
                if status == "closed":
                    fill = fetched.get("average") or fetched.get("price") or fallback_price
                    logger.info("[%s] Order %s confirmed @ %.4f", symbol, order_id, fill)
                    return float(fill)
                elif status in ("canceled", "rejected", "expired"):
                    logger.error("[%s] Order %s status: %s", symbol, order_id, status)
                    return fallback_price
            except Exception as exc:
                logger.warning("[%s] Error confirming order (attempt %d): %s", symbol, attempt, exc)
            time.sleep(config.RETRY_DELAY_SECONDS)
        return fallback_price

    # ─── Helpers ──────────────────────────────────────────────────────────────────

    @staticmethod
    def _compute_pnl(pos: Position, exit_price: float) -> float:
        if pos.side == "buy":
            return (exit_price - pos.entry_price) * pos.size
        return (pos.entry_price - exit_price) * pos.size

    @staticmethod
    def _log_trade(
        action: str, symbol: str, side: Side, price: float, size: float,
        order_id: str, pnl: float = 0.0, sl: float = 0.0, tp: float = 0.0,
        reason: str = "",
    ) -> None:
        mode = "DRY-RUN" if config.DRY_RUN else "LIVE"
        now = datetime.now(timezone.utc).isoformat()
        msg = (
            f"TRADE | {now} | {mode} | {action} | {side.upper()} | {symbol} | "
            f"price={price:.4f} | size={size:.6f} | order_id={order_id}"
        )
        if action == "OPEN":
            msg += f" | SL={sl:.4f} | TP={tp:.4f}"
        if action == "CLOSE":
            msg += f" | PnL={pnl:+.4f} | reason={reason}"
        logger.info(msg)
