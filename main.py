"""
main.py
-------
Main orchestrator for the Binance Trading Bot.
Supports multi-symbol analysis, low-capital safety, backtesting,
graceful shutdown, and Telegram notifications.
"""

import os
import sys
import time
import signal
import logging
import traceback
from datetime import datetime, timezone

# ─── Bootstrap logging BEFORE importing config ────────────────────────────────
logging.basicConfig(
    level=logging.DEBUG,
    format="%(asctime)s | %(levelname)-8s | %(name)s | %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
    handlers=[logging.StreamHandler(sys.stdout)],
)

import config   # noqa: E402
import notifier # noqa: E402

# ─── Reconfigure logging with config values ───────────────────────────────────
log_formatter = logging.Formatter(
    fmt="%(asctime)s | %(levelname)-8s | %(name)s | %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
root_logger = logging.getLogger()
root_logger.setLevel(getattr(logging, config.LOG_LEVEL, logging.INFO))
file_handler = logging.FileHandler(config.LOG_FILE, encoding="utf-8")
file_handler.setFormatter(log_formatter)
root_logger.addHandler(file_handler)
for h in root_logger.handlers:
    h.setFormatter(log_formatter)

logger = logging.getLogger("bot.main")

# ─── Module imports ───────────────────────────────────────────────────────────
import data_fetcher
import strategy
import risk_manager
from executor import Executor

# ─── Global state ─────────────────────────────────────────────────────────────
_running = True


def _signal_handler(signum, frame):
    global _running
    logger.info("Shutdown signal received (%s). Stopping after current cycle...", signum)
    print("\n\n⚠️  Shutdown requested. Finishing current cycle and stopping safely...\n")
    _running = False


signal.signal(signal.SIGINT, _signal_handler)
signal.signal(signal.SIGTERM, _signal_handler)


# ─── Multi-Symbol trading loop ────────────────────────────────────────────────

def run_live(bot: Executor) -> None:
    """
    Main trading loop. Each cycle iterates over all configured symbols,
    evaluates the strategy independently, and executes trades respecting
    the global position cap and minimum notional constraints.
    """
    notifier.send(
        f"🚀 Bot iniciado | {len(config.SYMBOLS)} símbolo(s)\n"
        f"{', '.join(config.SYMBOLS)}\n"
        f"{'DRY-RUN' if config.DRY_RUN else '🔴 LIVE'} | TF: {config.TIMEFRAME}"
    )
    logger.info(
        "Starting trading loop | symbols=%s | tf=%s | interval=%ds | max_pos=%d",
        config.SYMBOLS, config.TIMEFRAME, config.LOOP_INTERVAL_SECONDS, config.MAX_OPEN_POSITIONS,
    )

    while _running:
        cycle_start = datetime.now(timezone.utc)
        print(f"\n{'─'*60}")
        print(f"[{cycle_start.strftime('%Y-%m-%d %H:%M:%S')} UTC] Cycle | "
              f"Open positions: {bot.open_count}/{config.MAX_OPEN_POSITIONS}")
        print(f"{'─'*60}")

        # ── Iterate symbols in priority order ─────────────────────────────
        for symbol in config.SYMBOLS:
            if not _running:
                break
            try:
                _process_symbol(bot, symbol)
            except Exception as exc:
                logger.exception("[%s] Unhandled error: %s", symbol, exc)
                notifier.send(f"❌ Error en {symbol}: {exc}")

        _sleep_between_cycles()

    logger.info("Trading loop stopped.")
    print("\n✅ Bot stopped cleanly.")


def _process_symbol(bot: Executor, symbol: str) -> None:
    """
    Analyze and act on a single symbol for one cycle.

    Flow:
      1. Fetch OHLCV data
      2. Check SL/TP on existing position
      3. Evaluate strategy
      4. Execute trade if conditions met
    """
    # ── 1. Fetch market data ───────────────────────────────────────────────
    df = data_fetcher.fetch_ohlcv(symbol=symbol)
    if df is None:
        print(f"  [{symbol}] ⚠️  No data — skipping")
        logger.warning("[%s] No data received. Skipping.", symbol)
        return

    current_price = float(df["close"].iloc[-1])

    # ── 2. Check SL/TP on existing position ───────────────────────────────
    if bot.has_open_position(symbol):
        pos = bot.get_position(symbol)
        print(
            f"  [{symbol}] 📌 {pos.side.upper()} @ {pos.entry_price:.4f} | "
            f"Now: {current_price:.4f} | SL={pos.stop_loss:.4f} | TP={pos.take_profit:.4f}"
        )
        closed = bot.check_sl_tp(symbol, current_price)
        if closed:
            return   # Position closed this cycle — don't re-evaluate signal

    # ── 3. Evaluate strategy ───────────────────────────────────────────────
    result = strategy.evaluate(df)
    if result is None:
        print(f"  [{symbol}] ⚠️  Strategy returned None")
        return

    # Console log — aligned for easy scanning
    signal_icon = {"BUY": "📈", "SELL": "📉", "HOLD": "⏸️ "}.get(result.signal, "❓")
    print(
        f"  [{symbol}] {signal_icon} {result.signal} | "
        f"EMA50={result.ema_fast:.2f} EMA200={result.ema_slow:.2f} RSI={result.rsi:.1f}"
    )

    # Only send Telegram on actionable signals (not HOLD) to reduce spam
    if result.signal != "HOLD":
        notifier.send(f"{signal_icon} [{symbol}] {result.signal} | RSI={result.rsi:.1f} | Price={current_price:.4f}")

    # ── 4. Act on signal ───────────────────────────────────────────────────
    if result.signal == "BUY" and not bot.has_open_position(symbol):
        _try_buy(bot, symbol, df, current_price)

    elif result.signal == "SELL" and bot.has_open_position(symbol):
        pos = bot.get_position(symbol)
        if pos.side == "buy":
            logger.info("[%s] SELL signal → closing long position.", symbol)
            bot.close_position(symbol, current_price, "SELL signal from strategy")

    elif result.signal == "HOLD":
        logger.debug("[%s] HOLD — no action.", symbol)


def _try_buy(bot: Executor, symbol: str, df, current_price: float) -> None:
    """
    Attempt to open a BUY position:
      1. Check global position cap
      2. Fetch balance
      3. Compute risk parameters
      4. Validate notional and balance
      5. Place order
    """
    # Check position cap early (before the expensive balance fetch)
    if not bot.can_open_new():
        logger.info(
            "[%s] BUY skipped: max positions already open (%d/%d).",
            symbol, bot.open_count, config.MAX_OPEN_POSITIONS,
        )
        print(f"  [{symbol}] 📈 BUY → Skipped (max {config.MAX_OPEN_POSITIONS} positions reached)")
        return

    # Fetch current balance
    quote = symbol.split("/")[-1]   # 'USDT' from 'BTC/USDT'
    balance = data_fetcher.fetch_balance(quote)
    if balance is None:
        logger.warning("[%s] Could not fetch balance. Skipping BUY.", symbol)
        return

    # Minimum balance gate — don't even try if we have less than the notional minimum
    if balance < config.MIN_TRADE_NOTIONAL:
        logger.warning(
            "[%s] Trade skipped: balance $%.4f < minimum notional $%.2f.",
            symbol, balance, config.MIN_TRADE_NOTIONAL,
        )
        print(f"  [{symbol}] 📈 BUY → Skipped (insufficient capital: ${balance:.2f})")
        return

    # Compute risk parameters
    risk = risk_manager.calculate(df, balance, current_price, "buy")
    if risk is None:
        logger.warning("[%s] Risk calculation failed. Skipping BUY.", symbol)
        return

    # Validate balance vs order cost
    if not risk_manager.has_sufficient_balance(balance, current_price, risk.position_size):
        logger.warning("[%s] Insufficient balance for BUY.", symbol)
        return

    # Place the order (executor handles notional check, position cap, and logging)
    pos = bot.open_position(symbol, "buy", risk)
    if pos:
        print(
            f"  [{symbol}] 📈 BUY → Executed @ {pos.entry_price:.4f} | "
            f"Size: {pos.size:.6f} | SL: {pos.stop_loss:.4f} | TP: {pos.take_profit:.4f}"
        )
    # If pos is None, executor already printed the reason


# ─── Helpers ──────────────────────────────────────────────────────────────────

def _sleep_between_cycles() -> None:
    """Sleep between cycles, waking every 5s to respond to shutdown signals."""
    total = config.LOOP_INTERVAL_SECONDS
    elapsed = 0
    while elapsed < total and _running:
        time.sleep(min(5, total - elapsed))
        elapsed += 5


# ─── Backtesting ──────────────────────────────────────────────────────────────

def run_backtest() -> None:
    """
    Candle-by-candle backtest for each configured symbol.
    Uses the same strategy logic without placing real orders.
    """
    import pandas as pd

    logger.info("Starting BACKTEST: %s → %s", config.BACKTEST_START, config.BACKTEST_END)
    print(f"\n{'─'*60}")
    print(f"  BACKTEST: {config.BACKTEST_START} → {config.BACKTEST_END}")
    print(f"  Symbols: {', '.join(config.SYMBOLS)} | Capital: ${config.INITIAL_CAPITAL:.2f}")
    print(f"{'─'*60}\n")

    try:
        since_ms = int(
            datetime.strptime(config.BACKTEST_START, "%Y-%m-%d")
            .replace(tzinfo=timezone.utc).timestamp() * 1000
        )
    except ValueError as exc:
        logger.error("Invalid BACKTEST_START: %s", exc)
        return

    all_results = {}

    for symbol in config.SYMBOLS:
        print(f"\n  {'='*40}")
        print(f"  [{symbol}] Running backtest...")
        try:
            raw = data_fetcher.exchange.fetch_ohlcv(
                symbol, config.TIMEFRAME, since=since_ms, limit=1000
            )
        except Exception as exc:
            logger.error("[%s] Failed to fetch backtest data: %s", symbol, exc)
            continue

        df_full = pd.DataFrame(raw, columns=["timestamp", "open", "high", "low", "close", "volume"])
        df_full["timestamp"] = pd.to_datetime(df_full["timestamp"], unit="ms", utc=True)
        end_dt = pd.Timestamp(config.BACKTEST_END + "T23:59:59", tz="UTC")
        df_full = df_full[df_full["timestamp"] <= end_dt].reset_index(drop=True)

        capital = config.INITIAL_CAPITAL
        trades = []
        open_pos = None
        min_window = max(config.EMA_SLOW, config.RSI_PERIOD) + 10

        for i in range(min_window, len(df_full)):
            window = df_full.iloc[:i].copy()
            current_price = float(df_full["close"].iloc[i])
            result = strategy.evaluate(window)
            if result is None:
                continue

            if open_pos:
                sl_hit = current_price <= open_pos["sl"]
                tp_hit = current_price >= open_pos["tp"]
                if sl_hit or tp_hit:
                    pnl = (current_price - open_pos["entry"]) * open_pos["size"]
                    capital += pnl
                    reason = "SL" if sl_hit else "TP"
                    trades.append({"action": "CLOSE", "reason": reason, "pnl": pnl})
                    print(f"    {'✅' if pnl >= 0 else '❌'} [{reason}] @ {current_price:.4f} | PnL: {pnl:+.4f}")
                    open_pos = None

            if not open_pos and result.signal == "BUY":
                risk = risk_manager.calculate(window, capital, current_price, "buy")
                if risk and risk.position_size * current_price >= config.MIN_TRADE_NOTIONAL:
                    open_pos = {"entry": current_price, "size": risk.position_size,
                                "sl": risk.stop_loss_price, "tp": risk.take_profit_price}
                    trades.append({"action": "OPEN", "price": current_price})
                    print(f"    📈 BUY @ {current_price:.4f} | SL={risk.stop_loss_price:.4f} | TP={risk.take_profit_price:.4f}")

            elif open_pos and result.signal == "SELL":
                pnl = (current_price - open_pos["entry"]) * open_pos["size"]
                capital += pnl
                trades.append({"action": "CLOSE", "reason": "SELL", "pnl": pnl})
                print(f"    {'✅' if pnl >= 0 else '❌'} [SELL] @ {current_price:.4f} | PnL: {pnl:+.4f}")
                open_pos = None

        closed = [t for t in trades if t["action"] == "CLOSE"]
        wins = sum(1 for t in closed if t.get("pnl", 0) > 0)
        total_pnl = sum(t.get("pnl", 0) for t in closed)
        win_rate = wins / len(closed) * 100 if closed else 0
        all_results[symbol] = {"trades": len(closed), "wins": wins, "pnl": total_pnl,
                               "win_rate": win_rate, "final_capital": capital}
        print(f"    → {len(closed)} trades | Win: {win_rate:.1f}% | PnL: {total_pnl:+.4f} | Capital: {capital:.2f}")

    # Summary table
    print(f"\n{'─'*60}")
    print(f"  BACKTEST SUMMARY")
    print(f"{'─'*60}")
    for sym, r in all_results.items():
        ret = (r["final_capital"] - config.INITIAL_CAPITAL) / config.INITIAL_CAPITAL * 100
        print(f"  {sym:<12} | Trades: {r['trades']:3d} | Win: {r['win_rate']:.1f}% | "
              f"PnL: {r['pnl']:+.4f} | Return: {ret:+.2f}%")
    print(f"{'─'*60}\n")


# ─── Entrypoint ───────────────────────────────────────────────────────────────

def main():
    config.print_config_summary()

    if config.BACKTEST_MODE:
        run_backtest()
        return

    bot = Executor()
    mode_label = "🔴 LIVE TRADING" if not config.DRY_RUN else "🟡 DRY RUN"
    syms = ", ".join(config.SYMBOLS)
    print(f"  {mode_label} | Symbols: {syms} | TF: {config.TIMEFRAME}")
    print("  Press Ctrl+C to stop cleanly.\n")
    logger.info("Bot started | Mode=%s | Symbols=%s | TF=%s",
                "LIVE" if not config.DRY_RUN else "DRY-RUN", config.SYMBOLS, config.TIMEFRAME)

    run_live(bot)


if __name__ == "__main__":
    try:
        main()
    except EnvironmentError as exc:
        print(f"\n❌ Configuration Error: {exc}\n")
        sys.exit(1)
    except Exception as exc:
        logger.critical("Fatal error: %s\n%s", exc, traceback.format_exc())
        notifier.send(f"💀 Bot crashed: {exc}")
        print(f"\n❌ Fatal error: {exc}")
        sys.exit(1)
