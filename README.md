# AlgoBacktest Core

An object-oriented backtesting framework for discretionary-style trading strategies, built to
test them honestly rather than flatteringly. It runs on tick data or candles, simulates portfolio
equity from the resulting trades, and resamples that result with Monte Carlo to ask how much of it
is edge and how much is one lucky path.

## How it came about

The skeleton — `Trade`, `Position`, `PositionManager`, `BacktestEngine`, `BaseStrategy` and the
first strategy — was written by hand, without AI, as my own practice while studying for the Python
PCAP exam (passed April 2026, 91%). From May 2026 onward the newer modules were built with Claude
Code: the tick and bar runners, the trades DataFrame, the news filter, the equity simulator and
Monte Carlo.

Market data and strategy results are kept locally, not in this repository — the tick tape alone is
7.6 GB. Happy to show either to anyone genuinely interested.

## Why it exists

A backtest is easy to write and easy to fool yourself with. Most of the work here went into the
second problem. Every fill rule is stated explicitly, the lookahead-sensitive parts are documented
where they live, and several measured bugs are recorded rather than quietly patched — because a
framework that has never been caught lying has usually just not been checked.

A few examples of what that means in practice, all found by measurement against the raw tick tape:

- m5 candles aggregated from M1 were **shifted by one minute**, agreeing with the tape on 19% of
  bars. Fixed: 100%.
- Resting orders **survived the session that armed them** and filled at the next open, across a
  93-point weekend gap, at a price that never traded.
- 21% of fills took the resting level even when the tick had already **traded through it** —
  free money the market never offered.
- Entry orders fired on the **first tick of a time window** using a level price had passed hours
  earlier, outside it.

Each of those made results look better than reality. The repository's commit messages carry the
before-and-after numbers.

## Data it works with

| Kind | Source | Used for |
|---|---|---|
| Tick tape | Databento GLBX.MDP3, NQ futures (`trades` schema) | Exact fills: entry, stop and target resolved by chronology |
| M1 / m5 OHLC | Same tape, aggregated | Indicators, regime, levels |
| m5 OHLC (candles only) | Dukascopy NAS100 CFD, 11 years | Long-history testing where no tick data exists |
| Event calendar | Hand-built CSV (`date,event,importance`) | Skipping or isolating CPI / NFP / FOMC days |

Tick data makes the difference where it matters. When one bar contains both the stop and the
target, bar data cannot say which came first; ticks can. Everything else is a compromise around
that fact.

## How a test runs

1. **Load** — OHLC through `DataLoader`, ticks through `TickDataLoader` (chunked, because the tape
   does not fit in RAM).
2. **Prepare** — each strategy computes its indicators once over the whole series in `prepare()`.
   Anything lag-sensitive is shifted here, so the rest of the run cannot see the future.
3. **Run** — `run_backtest(df, strategies, tick_loader, mode=...)` in one of four modes:

   | Mode | Resolution | For |
   |---|---|---|
   | `SL_TP` | candle signal, tick exits | one trade per strategy per day |
   | `CONDITION_CLOSE` | candle signal, timed exit | strategies with no stop or target |
   | `TICK_DRIVEN` | bar state, tick execution | many trades a day, one position at a time |
   | `BAR_DRIVEN` | bars only, stop-first | tapes with no ticks (the CFD history) |

4. **Collect** — `engine.trades_dataframe()` returns one row per trade; `export_trades()` writes
   it to CSV. This frame is the handoff to everything downstream.
5. **Simulate equity** — `EquitySimulator` turns those trades into a curve: risk per strategy in
   R, a cap on total open risk, a dollar value for 1R.
6. **Stress it** — `MonteCarlo` resamples the sequence for drawdown distribution, risk of ruin,
   significance, and dependence on the best trades.

Steps 5 and 6 read the trades file, so they re-run in seconds. Only steps 1–3 cost real time
(about 20 minutes over 11 years of candles).

## Quick start

```python
from main import run_backtest
from data.data_loader import DataLoader
from data.news_calendar import NewsCalendar
from strategies.ema_regime_strategy import EmaRegimeStrategy
from analysis.equity import EquitySimulator
from analysis.monte_carlo import MonteCarlo
from datetime import time

data = DataLoader('data/NQ_M5_OHLC.csv').load_data()
news = NewsCalendar('data/news_days.csv'); news.load()

strategies = [
    EmaRegimeStrategy('NAS100', side='BUY', entry_atr=2, stop_atr=1, target_atr=2,
                      entry_window=(time(10, 0), time(12, 0)), eod_exit=time(16, 0),
                      news_calendar=news, trade_news_days=False),
]

engine = run_backtest(data, strategies, None, mode='BAR_DRIVEN')
engine.strategy_report()
engine.export_trades('out/trades.csv')

equity = EquitySimulator('out/trades.csv', r_value_usd=100, max_open_risk=3.0)
equity.report(log_to='out/backtest_log.csv', log_md='out/backtest_log.md')

MonteCarlo(equity, r_value_usd=100, simulations=5_000).report()
```

`main.py` holds worked configurations for every strategy in the repo; most are commented out.

## What's in each module

| Module | Holds |
|---|---|
| `engine/trade.py` | A closed trade: PnL, R multiple, risk in points, `to_dict()` |
| `engine/position.py` | An open position; SL/TP checks against a price or a whole bar |
| `engine/position_manager.py` | Several open positions at once |
| `engine/backtest_engine.py` | Orchestration, tick and bar exits, trades DataFrame, conflict accounting |
| `strategies/base_strategy.py` | Abstract base, news-day gating |
| `strategies/ema_regime_strategy.py` | H1 EMA-band regime, ATR-scaled corrections (the current focus) |
| `strategies/lpp_strategy.py` | Pivot-level strategy (the original one) |
| `strategies/bucket_strategy.py` | Volume-delta strategy over a time bucket |
| `data/tick_data_loader.py` | Tick CSV, chunked, indexed per day |
| `data/news_calendar.py` | Economic-event days |
| `analysis/equity.py` | Equity curve, drawdown, portfolio metrics, run logs |
| `analysis/monte_carlo.py` | Four resampling methods and the four questions they answer |
| `main.py` | The four runners and worked configurations |

Each module's docstrings carry the detail — the fill conventions, the anti-lookahead guarantees,
which Monte Carlo method suits which strategy and why. `EmaRegimeStrategy` and `MonteCarlo` are
the two worth reading first.

## Caveats worth knowing

**Candle results are not tick results.** `BAR_DRIVEN` assumes the stop filled first whenever a bar
spans both levels. That is deliberately pessimistic, and how much it costs depends entirely on the
parameters: at entry 5 / stop 3 / target 7 ATR a conflicting bar needs a 10-ATR range and never
occurs, while at 1/1/1 it hits 3.3% of trades and moves the total from +61R to +101R. The engine
counts conflicted bars so this is visible rather than assumed.

**The bar runner takes slightly more trades than the tick runner.** On identical data it is a
superset — around 8% more entries, all verified against the tape. The one-shot entry rule cannot
see a touch hidden inside an earlier bar, so an episode ticks would have spent stays live. That gap
is resolution, not a bug.

**The CFD history is a different instrument.** Dukascopy's NAS100 is the cash index, not NQ
futures: continuous prices, fractional volume, and a basis against futures whose median divergence
measures 134 points and drifts. It buys 11 years of history at the cost of not being the thing you
would trade. Never mix levels derived from it with NQ execution.

**Monte Carlo bounds luck, not overfitting.** A p-value here says the result is unlikely on a
no-edge null. It says nothing about parameters chosen on the same sample — that needs
out-of-sample or walk-forward testing, which this repo does not yet do.

**Choosing the wrong resampling method understates risk.** Trades inside a day are correlated
(+0.19 on the CFD set), so shuffling individual trades breaks up clusters of losses: it reports a
median worst drawdown of −27.5R where the realised figure was −34.96R. `MonteCarlo` measures the
dependence and recommends a method instead of defaulting to the textbook one.

**Results are in R, not in currency, until you say otherwise.** One R is what a trade risks. That
keeps strategies comparable across instruments — but position sizing is a separate decision, and
the Monte Carlo drawdown distribution is the input to it.

## Development log

| Date | What |
|---|---|
| 2026-05-04 | Initial skeleton: trade, position, manager, engine, base strategy, LPP strategy |
| 2026-05-04 | 230 days of NQ EOBI tick data pulled from Databento, with a cost check first |
| 2026-05-27 | Multi-asset support across strategy and base class |
| 2026-06-06 | Tick loader parametrised, ticker de-hardcoded from the engine |
| 2026-06-21 | Bucket strategy: volume delta over a time bucket |
| 2026-09-15 | `EmaRegimeStrategy` and `TICK_DRIVEN`: many trades a day, one at a time |
| 2026-09-15 | Trades DataFrame and CSV export |
| 2026-09-15 | `BAR_DRIVEN` runner, conflicted-bar accounting, news-day filter |
| 2026-09-16 | `EquitySimulator`: curve, drawdown, portfolio metrics, run logs |
| 2026-09-16 | `MonteCarlo`: four resampling methods, method chosen from measured dependence |

## Next

Out-of-sample and walk-forward testing — the gap Monte Carlo cannot close. Beyond that, more NQ
tick history, since eight months is thin for a filter this selective.

## Stack

Python 3.10+, pandas, numpy. Tick data via the Databento client.
