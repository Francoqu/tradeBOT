"""
analytics.py
------------
P&L reporting and detailed backtesting.
Run standalone:
    python analytics.py --pnl              # show trades from bot.log
    python analytics.py --backtest         # run backtest on all SYMBOLS
    python analytics.py --backtest --symbol ETH/USDT --start 2024-01-01 --end 2024-06-01
"""

import re
import sys
import argparse
from datetime import datetime, timezone
from typing import Optional

import pandas as pd

import config
import data_fetcher
import strategy
import risk_manager


# ─────────────────────────────────────────────────────────────────────────────
# P&L TRACKER  (reads bot.log)
# ─────────────────────────────────────────────────────────────────────────────

def show_pnl(log_file: str = config.LOG_FILE) -> None:
    """
    Parse bot.log for TRADE entries and print a full P&L report.
    Works for both DRY-RUN and LIVE sessions.
    """
    try:
        with open(log_file, "r", encoding="utf-8") as f:
            lines = f.readlines()
    except FileNotFoundError:
        print(f"\n❌ Log file '{log_file}' not found. Run the bot first.\n")
        return

    # Match lines like:
    # TRADE | 2024-... | DRY-RUN | OPEN  | BUY | BTC/USDT | price=... | size=... | ...
    pattern = re.compile(
        r"TRADE \| (?P<ts>[^\|]+) \| (?P<mode>[^\|]+) \| (?P<action>[^\|]+) \| "
        r"(?P<side>[^\|]+) \| (?P<symbol>[^\|]+) \| price=(?P<price>[0-9.]+) \| "
        r"size=(?P<size>[0-9.]+).*?"
        r"(?:PnL=(?P<pnl>[+-]?[0-9.]+))?.*?"
        r"(?:reason=(?P<reason>.+))?"
    )

    trades = []
    for line in lines:
        if "TRADE |" not in line:
            continue
        m = pattern.search(line)
        if not m:
            continue
        trades.append({
            "ts":     m.group("ts").strip(),
            "mode":   m.group("mode").strip(),
            "action": m.group("action").strip(),
            "side":   m.group("side").strip(),
            "symbol": m.group("symbol").strip(),
            "price":  float(m.group("price")),
            "size":   float(m.group("size")),
            "pnl":    float(m.group("pnl")) if m.group("pnl") else None,
            "reason": m.group("reason").strip() if m.group("reason") else "",
        })

    if not trades:
        print("\n⚠️  No TRADE entries found in log. No trades have been executed yet.\n")
        return

    closed = [t for t in trades if t["action"] == "CLOSE" and t["pnl"] is not None]

    # ── Per-symbol breakdown ────────────────────────────────────────────────
    symbols_seen = sorted({t["symbol"] for t in trades})
    mode = trades[-1]["mode"] if trades else "?"

    print(f"\n{'═'*62}")
    print(f"  📊 P&L REPORT  [{mode}]")
    print(f"{'═'*62}")

    grand_pnl = 0.0
    grand_trades = 0
    grand_wins = 0

    for sym in symbols_seen:
        sym_closed = [t for t in closed if t["symbol"] == sym]
        if not sym_closed:
            # Symbol has open trades but no closed ones
            sym_open = [t for t in trades if t["symbol"] == sym and t["action"] == "OPEN"]
            print(f"\n  {sym}")
            print(f"    Open positions : {len(sym_open)}  |  No closed trades yet")
            continue

        pnls = [t["pnl"] for t in sym_closed]
        total = sum(pnls)
        wins  = sum(1 for p in pnls if p > 0)
        losses= len(pnls) - wins
        best  = max(pnls)
        worst = min(pnls)
        avg   = total / len(pnls) if pnls else 0
        wr    = wins / len(pnls) * 100 if pnls else 0
        grand_pnl    += total
        grand_trades += len(pnls)
        grand_wins   += wins

        print(f"\n  {sym}")
        print(f"    Trades   : {len(pnls)}  (✅ {wins} wins  |  ❌ {losses} losses  |  WR: {wr:.1f}%)")
        print(f"    Total PnL: {'+'if total>=0 else ''}{total:.4f} USDT")
        print(f"    Avg PnL  : {'+'if avg>=0 else ''}{avg:.4f} | Best: +{best:.4f} | Worst: {worst:.4f}")
        print(f"    Last close: {sym_closed[-1]['ts'][:19]}  reason={sym_closed[-1]['reason']}")

    # ── Grand totals ────────────────────────────────────────────────────────
    grand_wr = grand_wins / grand_trades * 100 if grand_trades else 0
    print(f"\n{'─'*62}")
    print(f"  TOTAL  |  Trades: {grand_trades}  |  WR: {grand_wr:.1f}%  |  PnL: {'+'if grand_pnl>=0 else ''}{grand_pnl:.4f} USDT")
    print(f"{'═'*62}\n")


# ─────────────────────────────────────────────────────────────────────────────
# DETAILED BACKTESTER
# ─────────────────────────────────────────────────────────────────────────────

def run_backtest(
    symbols: Optional[list] = None,
    start: str = config.BACKTEST_START,
    end:   str = config.BACKTEST_END,
    initial_capital: float = config.INITIAL_CAPITAL,
    show_trades: bool = True,
) -> dict:
    """
    Candle-by-candle backtest for each symbol.
    Shows individual trades, equity curve summary, and per-symbol stats.

    Parameters
    ----------
    symbols         : List of symbols to test (defaults to config.SYMBOLS)
    start / end     : Date range 'YYYY-MM-DD'
    initial_capital : Starting USDT balance
    show_trades     : Print each trade to console

    Returns
    -------
    dict: {symbol: {trades, wins, losses, pnl, win_rate, final_capital, ...}}
    """
    symbols = symbols or config.SYMBOLS

    try:
        since_ms = int(
            datetime.strptime(start, "%Y-%m-%d")
            .replace(tzinfo=timezone.utc).timestamp() * 1000
        )
        end_dt = pd.Timestamp(end + "T23:59:59", tz="UTC")
    except ValueError as exc:
        print(f"❌ Invalid date format: {exc}")
        return {}

    print(f"\n{'═'*65}")
    print(f"  📈 BACKTEST SIMULATION")
    print(f"{'═'*65}")
    print(f"  Period  : {start}  →  {end}")
    print(f"  Symbols : {', '.join(symbols)}")
    print(f"  Capital : ${initial_capital:.2f} USDT  |  TF: {config.TIMEFRAME}")
    print(f"  Strategy: EMA{config.EMA_FAST}/{config.EMA_SLOW} + RSI({config.RSI_PERIOD})")
    print(f"  Risk    : {config.RISK_PER_TRADE*100:.1f}% per trade  |  R:R 1:{config.RISK_REWARD_RATIO}")
    print(f"{'═'*65}")

    all_results = {}

    for symbol in symbols:
        print(f"\n{'─'*65}")
        print(f"  [{symbol}]  Fetching data...")

        try:
            raw = data_fetcher.exchange.fetch_ohlcv(
                symbol, config.TIMEFRAME, since=since_ms, limit=1000
            )
        except Exception as exc:
            print(f"  ❌ Failed to fetch data: {exc}")
            continue

        if not raw or len(raw) < 210:
            print(f"  ⚠️  Insufficient data ({len(raw) if raw else 0} candles). Skipping.")
            continue

        df_full = pd.DataFrame(raw, columns=["timestamp","open","high","low","close","volume"])
        df_full["timestamp"] = pd.to_datetime(df_full["timestamp"], unit="ms", utc=True)
        df_full = df_full[df_full["timestamp"] <= end_dt].reset_index(drop=True)

        print(f"  Candles : {len(df_full)}  ({df_full['timestamp'].iloc[0].date()} → {df_full['timestamp'].iloc[-1].date()})")
        print(f"{'─'*65}")

        capital   = initial_capital
        open_pos  = None
        trade_log = []
        min_window= max(config.EMA_SLOW, config.RSI_PERIOD) + 10

        for i in range(min_window, len(df_full)):
            window= df_full.iloc[:i].copy()
            row   = df_full.iloc[i]
            price = float(row["close"])
            ts    = str(row["timestamp"])[:16]

            result = strategy.evaluate(window)
            if result is None:
                continue

            # ── Check SL / TP ──────────────────────────────────────────────
            if open_pos:
                sl_hit = price <= open_pos["sl"]
                tp_hit = price >= open_pos["tp"]
                if sl_hit or tp_hit:
                    pnl    = (price - open_pos["entry"]) * open_pos["size"]
                    capital += pnl
                    exit_r = "🎯 TP" if tp_hit else "⛔ SL"
                    side_emoji = "✅" if pnl >= 0 else "❌"
                    trade_log.append({
                        "open_ts":  open_pos["ts"], "close_ts": ts,
                        "open_p":   open_pos["entry"], "close_p": price,
                        "size":     open_pos["size"], "pnl": pnl,
                        "reason":   exit_r, "capital_after": capital,
                    })
                    if show_trades:
                        print(
                            f"  {side_emoji} {exit_r} | {ts} | "
                            f"Entry {open_pos['entry']:.4f} → Exit {price:.4f} | "
                            f"PnL: {'+'if pnl>=0 else ''}{pnl:.4f} | Capital: {capital:.2f}"
                        )
                    open_pos = None

            # ── Enter on BUY ───────────────────────────────────────────────
            if open_pos is None and result.signal == "BUY":
                risk = risk_manager.calculate(window, capital, price, "buy")
                if risk and risk.position_size * price >= config.MIN_TRADE_NOTIONAL:
                    open_pos = {
                        "ts": ts, "entry": price,
                        "size": risk.position_size,
                        "sl":   risk.stop_loss_price,
                        "tp":   risk.take_profit_price,
                    }
                    if show_trades:
                        print(
                            f"  📈 BUY  | {ts} | {price:.4f} | "
                            f"Size: {risk.position_size:.6f} | "
                            f"SL: {risk.stop_loss_price:.4f} | TP: {risk.take_profit_price:.4f}"
                        )

            # ── Exit on SELL ───────────────────────────────────────────────
            elif open_pos and result.signal == "SELL":
                pnl    = (price - open_pos["entry"]) * open_pos["size"]
                capital += pnl
                side_emoji = "✅" if pnl >= 0 else "❌"
                trade_log.append({
                    "open_ts":  open_pos["ts"], "close_ts": ts,
                    "open_p":   open_pos["entry"], "close_p": price,
                    "size":     open_pos["size"], "pnl": pnl,
                    "reason":   "📉 SELL", "capital_after": capital,
                })
                if show_trades:
                    print(
                        f"  {side_emoji} SELL | {ts} | "
                        f"Entry {open_pos['entry']:.4f} → Exit {price:.4f} | "
                        f"PnL: {'+'if pnl>=0 else ''}{pnl:.4f} | Capital: {capital:.2f}"
                    )
                open_pos = None

        # ── Symbol summary ─────────────────────────────────────────────────
        closed = trade_log
        wins   = [t for t in closed if t["pnl"] > 0]
        losses = [t for t in closed if t["pnl"] <= 0]
        total_pnl    = sum(t["pnl"] for t in closed)
        avg_win      = sum(t["pnl"] for t in wins)   / len(wins)   if wins   else 0
        avg_loss     = sum(t["pnl"] for t in losses) / len(losses) if losses else 0
        best_trade   = max((t["pnl"] for t in closed), default=0)
        worst_trade  = min((t["pnl"] for t in closed), default=0)
        win_rate     = len(wins) / len(closed) * 100 if closed else 0
        ret_pct      = (capital - initial_capital) / initial_capital * 100
        profit_factor= abs(sum(t["pnl"] for t in wins) / sum(t["pnl"] for t in losses)) if losses and sum(t["pnl"] for t in losses) != 0 else float("inf")

        # Longest losing streak
        streak = max_streak = 0
        for t in closed:
            streak = streak + 1 if t["pnl"] <= 0 else 0
            max_streak = max(max_streak, streak)

        result_row = {
            "trades": len(closed), "wins": len(wins), "losses": len(losses),
            "win_rate": win_rate, "pnl": total_pnl, "return_pct": ret_pct,
            "final_capital": capital, "avg_win": avg_win, "avg_loss": avg_loss,
            "best_trade": best_trade, "worst_trade": worst_trade,
            "profit_factor": profit_factor, "max_loss_streak": max_streak,
        }
        all_results[symbol] = result_row

        ret_emoji = "✅" if ret_pct >= 0 else "❌"
        print(f"\n  {'─'*63}")
        print(f"  {symbol} RESULTS")
        print(f"  {'─'*63}")
        print(f"  Total trades   : {len(closed)}  (✅ {len(wins)} wins | ❌ {len(losses)} losses | WR: {win_rate:.1f}%)")
        print(f"  Total PnL      : {'+'if total_pnl>=0 else ''}{total_pnl:.4f} USDT")
        print(f"  {ret_emoji} Return         : {ret_pct:+.2f}%  (${initial_capital:.2f} → ${capital:.2f})")
        print(f"  Avg win/loss   : +{avg_win:.4f} / {avg_loss:.4f}")
        print(f"  Best / Worst   : +{best_trade:.4f} / {worst_trade:.4f}")
        print(f"  Profit factor  : {profit_factor:.2f}x")
        print(f"  Max loss streak: {max_streak} in a row")

    # ── Grand summary table ─────────────────────────────────────────────────
    if len(all_results) > 1:
        print(f"\n{'═'*65}")
        print(f"  SUMMARY TABLE")
        print(f"{'═'*65}")
        print(f"  {'Symbol':<12} {'Trades':>6} {'WR':>7} {'PnL':>10} {'Return':>8} {'PF':>6}")
        print(f"  {'─'*60}")
        for sym, r in all_results.items():
            pf_str = f"{r['profit_factor']:.2f}x" if r['profit_factor'] != float('inf') else "∞"
            print(
                f"  {sym:<12} {r['trades']:>6} {r['win_rate']:>6.1f}% "
                f"{r['pnl']:>+10.4f} {r['return_pct']:>+7.2f}% {pf_str:>6}"
            )
        print(f"{'═'*65}\n")

    return all_results


# ─────────────────────────────────────────────────────────────────────────────
# CLI ENTRYPOINT
# ─────────────────────────────────────────────────────────────────────────────

def _parse_args():
    p = argparse.ArgumentParser(
        description="Analytics CLI for the Binance Trading Bot",
        formatter_class=argparse.RawTextHelpFormatter,
    )
    p.add_argument("--pnl", action="store_true",
                   help="Show P&L report from bot.log")
    p.add_argument("--backtest", action="store_true",
                   help="Run backtest simulation")
    p.add_argument("--symbol", type=str, default=None,
                   help="Single symbol to backtest (e.g. ETH/USDT)")
    p.add_argument("--start", type=str, default=config.BACKTEST_START,
                   help=f"Start date YYYY-MM-DD (default: {config.BACKTEST_START})")
    p.add_argument("--end", type=str, default=config.BACKTEST_END,
                   help=f"End date YYYY-MM-DD (default: {config.BACKTEST_END})")
    p.add_argument("--capital", type=float, default=config.INITIAL_CAPITAL,
                   help=f"Starting capital in USDT (default: {config.INITIAL_CAPITAL})")
    p.add_argument("--no-trades", action="store_true",
                   help="Hide individual trade lines in backtest output")
    return p.parse_args()


if __name__ == "__main__":
    args = _parse_args()

    if not args.pnl and not args.backtest:
        print("\nUsage examples:")
        print("  python analytics.py --pnl")
        print("  python analytics.py --backtest")
        print("  python analytics.py --backtest --symbol ETH/USDT --start 2024-01-01 --end 2024-06-01")
        print("  python analytics.py --backtest --capital 10 --no-trades\n")
        sys.exit(0)

    if args.pnl:
        show_pnl()

    if args.backtest:
        symbols = [args.symbol] if args.symbol else config.SYMBOLS
        run_backtest(
            symbols=symbols,
            start=args.start,
            end=args.end,
            initial_capital=args.capital,
            show_trades=not args.no_trades,
        )
