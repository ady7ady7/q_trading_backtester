# AlgoBacktest Core

An object-oriented backtesting framework for discretionary-style trading strategies, built to
test them honestly. It runs on tick data or candles, simulates portfolio
equity from the resulting trades, and resamples that result with Monte Carlo to ask how much of it
is edge and how much is one lucky path.

## How it came about

The skeleton with `Trade`, `Position`, `PositionManager`, `BacktestEngine`, `BaseStrategy` and the
first strategy was written by hand, without AI, as my own practice while studying for the Python
PCAP exam (passed April 2026, 91%). From May 2026 onward the newer modules were built with Claude
Code as I actually need this for my trading hobby. With LLM I was able to add the bar runners, the trades DataFrame, the news filter, the equity simulator and Monte Carlo.

Market data and strategy results are kept locally, not in this repository, as the tick tape alone is
7.6 GB. It's possible to show some data and results with anyone genuinely interested.

## Why it exists

A backtest is easy to write and easy to fool yourself with. Most of the work here went into the
second problem. Every fill rule is stated explicitly, the lookahead-sensitive parts are documented
where they live, and several measured bugs are recorded rather than quietly patched, because a
framework that has never been caught lying has usually just not been checked.

A few examples of what that means in practice, all found by measurement against the raw tick tape:

- m5 candles aggregated from M1 were shifted by one minute
- Resting orders survived the session that armed them and filled at the next open, across a
  93-point weekend gap, at a price that never traded.
- 21% of fills took the resting level even when the tick had already traded through it, falsingly showing
  free money the market never offered.
- Entry orders fired on the first tick of a time window using a level price had passed hours
  earlier, outside it.

Each of those made results look better than reality. The repository's commit messages carry the
before-and-after numbers.

## Data it works with

| Kind | Source | Used for |
|---|---|---|
| Tick tape | Databento GLBX.MDP3, NQ futures (`trades` schema) | Exact fills: entry, stop and target resolved by chronology |
| M1 / m5 OHLC | Same tape, aggregated | Indicators, regime, levels |
| m5 OHLC (candles only) | Dukascopy NAS100 CFD, 11 years | Long-history testing where no tick data is available yet |
| Event calendar | LLM-built CSV (`date,event,importance`) | Skipping or isolating CPI / NFP / FOMC days |

Tick data makes the difference where it matters. When one bar contains both the stop and the
target, bar data cannot say which came first; ticks can. Everything else is a compromise around
that fact.

## How a test runs

1. **Load** OHLC data through `DataLoader` OR tick data through `TickDataLoader` (chunked, because the tape
   does not fit in RAM).
2. Each strategy computes its indicators once over the whole series in `prepare()`.
   Anything lag-sensitive is shifted here to avoid look-ahead bias.
3. **Run** — `run_backtest(df, strategies, tick_loader, mode=...)` in one of four modes:

   | Mode | Resolution | For |
   |---|---|---|
   | `SL_TP` | candle signal, tick exits | one trade per strategy per day |
   | `CONDITION_CLOSE` | candle signal, timed exit | strategies with no stop or target |
   | `TICK_DRIVEN` | bar state, tick execution | many trades a day, one position at a time |
   | `BAR_DRIVEN` | bars only, stop-first, which means if SL/TP occur in one candle, SL is hit (but this is also adjustable) | mostly CFD data for now, or less dynamic strategies that require less precision

4. `engine.trades_dataframe()` returns one row per trade; `export_trades()` writes
   it to CSV. This frame is the handoff to everything downstream.
5. **Simulate equity** as `EquitySimulator` turns those trades into a curve with adjustable risk per strategy in
   R, a cap on total open risk, a dollar value for 1R.
6. **Stress it** as `MonteCarlo` resamples the sequence for drawdown distribution, risk of ruin,
   significance, and dependence on the best trades.

Steps 5 and 6 read the trades file, so they re-run in seconds. Only steps 1–3 cost real time
(e.g. about 10 minutes over 11 years of candles).

## Quick start

```python
from main import run_backtest
from data.data_loader import DataLoader
from data.tick_data_loader import TickDataLoader
from strategies.lpp_strategy import LPPStrategy
from analysis.equity import EquitySimulator
from analysis.monte_carlo import MonteCarlo
from datetime import time

data = DataLoader('data/NQ_M1_OHLC.csv').load_data()
ticks = TickDataLoader('data/NQ_trades_raw.csv', timestamp_col='ts_recv_et',
                       timezone='America/New_York', chunk_size=4_000_000)
ticks.load_and_index_chunked()

strategies = [
    LPPStrategy('NQ', 'SELL', 'LS2_LS1_025', 'LS2_LS1_050', 'LS3',
                premarket_start=time(9, 30), premarket_end=time(10, 30),
                session_start=time(10, 30), session_end=time(16, 0)),
]

engine = run_backtest(data, strategies, ticks, mode='SL_TP')
engine.strategy_report()
engine.export_trades('out/trades.csv')

equity = EquitySimulator('out/trades.csv', r_value_usd=100, max_open_risk=3.0)
equity.report(log_to='out/backtest_log.csv', log_md='out/backtest_log.md')

MonteCarlo(equity, r_value_usd=100, simulations=5_000).report()
```

`main.py` holds worked configurations for each strategy and data source; most are commented out.

## What's in each module

The backtester is built in OOP paradigm, and every single position/trade/strategy is an object.

| Module | Holds |
|---|---|
| `engine/trade.py` | A closed trade: PnL, R multiple, risk in points, `to_dict()` | 
| `engine/position.py` | An open position; SL/TP checks against a price or a whole bar |
| `engine/position_manager.py` | Several open positions at once |
| `engine/backtest_engine.py` | Orchestration, tick and bar exits, trades DataFrame, conflict accounting |
| `strategies/base_strategy.py` | Abstract base, news-day gating |
| `strategies/ema_regime_strategy.py` | Regime/EMA-based strategy — _private, not in this repo_ |
| `strategies/lpp_strategy.py` | Pivot-level strategy (the original one) | 
| `strategies/bucket_strategy.py` | Volume-delta strategy — _private, not in this repo_ |
| `strategies/gbo_strategy.py` | Breakout strategy on gold — _private, not in this repo_ |
| `strategies/month_turn_strategy.py` | NQ-bonds directional strategy — _private, not in this repo_ |
| `strategies/mr_indices_strategy.py` | Mean-reversion strategy on indices — _private, not in this repo_ |
| `strategies/mon_amindex_strategy.py` | mon_amindex_strat — _private, not in this repo_ |
| `strategies/mr_night_strategy.py` | Overnight mean reversion on indices — _private, not in this repo_ |
| `data/tick_data_loader.py` | Tick CSV, chunked, indexed per day |
| `data/news_calendar.py` | Economic-event days |
| `analysis/equity.py` | Equity curve, drawdown, portfolio metrics, run logs |
| `analysis/monte_carlo.py` | Four resampling methods and the four questions they answer |
| `main.py` | The runners and worked configurations |

Each module's docstrings carry the detail — the fill conventions, the anti-lookahead guarantees,
which Monte Carlo method suits which strategy and why. `MonteCarlo` and `BacktestEngine` are the
two worth reading first.

Seven strategies are kept private. The framework runs them, but a working edge is not something I
publish; `LPPStrategy` is public and shows what a strategy has to implement.

## Caveats worth knowing

**Candle results are not tick results.** `BAR_DRIVEN` assumes the stop filled first whenever a bar
spans both levels. That is deliberately pessimistic by default, but it's also adjustable.

**The bar runner takes slightly more trades than the tick runner.** On identical data it is a
superset, around 8% more entries, all verified against the tape. The one-shot entry rule cannot
see a touch hidden inside an earlier bar, so an episode ticks would have spent stays live. That gap
is resolution, not a bug.

**Monte Carlo bounds luck, not overfitting.** A p-value here says the result is unlikely on a
no-edge null. It says nothing about parameters chosen on the same sample, as that needs
out-of-sample or walk-forward testing, which this repo does not yet do.

**Results are in R, not in currency, until you say otherwise.** One R is what a trade risks. That
keeps strategies comparable across instruments — but position sizing is a separate decision, and
the Monte Carlo drawdown distribution is the input to it.

## Development log

**Dec 2025 – Jun 2026 · written by hand, alongside PCAP study. The object model
first: `Trade`, `Position`, `PositionManager`, `BacktestEngine`, `BaseStrategy`, then the LPP pivot
strategy on it. Databento tick data pulled in May (230 days of NQ, cost-checked before the call),
then multi-asset support reworked through the strategy and base classes. Left the project for a while at that point.

**Jun – Sep 2026 · with LLM** — picked it back up for actual trading use. The tick loader
was the handover point; from there: the tick and bar runners, trades DataFrame and CSV export,
conflicted-bar accounting, the news filter, `EquitySimulator` and `MonteCarlo`. This stretch is
also where most of the measured bugs above were found — the tooling made it practical to check the
engine against the raw tape instead of trusting it.

## Next

- Future investments in more NQ tick data, since eight months is thin for a filter this selective.
- Walk-forward tests

## Stack

Python 3.10+, pandas, numpy. Tick data via the Databento client.

## Data file naming

Market data files carry a source tag at the end of the name:

| Tag | Source | Column schema |
|---|---|---|
| `_eobi` | Databento (exchange order book) | `candle_open, candle_close, open, high, low, close, bid_volume, ask_volume, vwap_rth, vwap_full` |
| `_cfd` | Dukascopy (CFD series) | `timestamp, open, high, low, close, volume` |
| `_cex` | CCXT (crypto exchanges) | `timestamp, open, high, low, close, volume` |

Why: the same instrument can exist in two versions sharing a base name while
holding completely different numbers. A real case from these repos — `NQ_M5_OHLC`
existed as a Dukascopy series (2015–2026) **and** as an EOBI set (2025–2026).
Without a tag it is easy to swap a backtest's input data and not notice: nothing
raises, the results are just different.

The tag goes at the **end** on purpose. Downstream code extracts the symbol with
`split('_')[0]` (and `[1]` for crypto pairs), so a trailing segment leaves that
parsing untouched.

Generated files are tagged automatically:
- `cross-market-etl-pipeline` — `csv_writer.generateFilename(..., sourceTag)`
- `q_trading_backtester/data_download.py` — writes `nq_trades_data_eobi.dbn.zst`
  straight into the shared store

Untagged names still resolve: the mappings in `data_paths.py` and
`shared/config.py` accept both forms.
