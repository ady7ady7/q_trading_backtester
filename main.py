

'''

This is the main.py for my professional backtesting framework for algotrading strategies
I'm working on this project as a part of my daily Python PCAP practice routine, using the small steps methodology

'''

import logging
import sys
from __init__ import __version__
import check_dependencies
import pandas as pd
from datetime import date, datetime, time
from typing import Literal

from engine.backtest_engine import BacktestEngine
from data.data_loader import DataLoader
from data.tick_data_loader import TickDataLoader
from data.news_calendar import NewsCalendar
from analysis.equity import EquitySimulator
from analysis.monte_carlo import MonteCarlo
from strategies.vwap_strategy import VwapStrategy
from strategies.lpp_strategy import LPPStrategy
from strategies.bucket_strategy import BucketStrategy
from strategies.ema_regime_strategy import EmaRegimeStrategy

BACKTEST_MODE = Literal['SL_TP', 'CONDITION_CLOSE', 'TICK_DRIVEN', 'BAR_DRIVEN']

def setup_logging():
    logger = logging.getLogger() #root logger, not __main__
    logger.setLevel(logging.DEBUG)

    stream_handler = logging.StreamHandler(sys.stdout)
    fmt = logging.Formatter('%(asctime)s [%(levelname)-8s] %(name)s: %(message)s')
    stream_handler.setFormatter(fmt)

    logger.addHandler(stream_handler)

    logger.debug('Logging in main initialized.')


def _entry_tick_matches(price: float, side: str, signal: str, entry_level: float) -> bool:
    """
    Return True if this tick qualifies as an entry for the given signal direction.

    BUY  entry: 'A' tick (aggressive seller hits our bid) at price <= entry_level
    SELL entry: 'B' tick (aggressive buyer lifts our ask) at price >= entry_level
    """
    if signal == 'BUY':
        return side == 'A' and price <= entry_level
    if signal == 'SELL':
        return side == 'B' and price >= entry_level
    return False


def _run_tick_driven(
    df: pd.DataFrame,
    strategies: list,
    tick_loader: TickDataLoader,
    backtest_engine: BacktestEngine,
) -> BacktestEngine:
    """
    Bar-and-tick interleaved runner for strategies that may trade several times a day.

    Unlike the candle-signal modes, a strategy here is not asked for one signal per candle.
    Instead, per day, the day's ticks are walked once in order and, at each m5 bar boundary, the
    strategy updates its own state (regime, extreme, levels) from the bar that just closed.
    Between boundaries the ticks resolve resting orders: entry, stop and target, so their ordering
    comes from chronology rather than from an assumption.

    Position discipline: at most one position per strategy at a time — a new one is never opened
    while the previous is still open — but any number of positions per day. Closing a trade does
    not re-arm the levels it came from; the strategy only offers a new entry once its own state
    says so (for the EMA regime strategy, once a new extreme has formed).

    The strategy must provide: bars_for_date, on_bar_close, entry_side, entry_tick_matches,
    fill_allowed_at, mark_filled, mark_spent, reset_episode, and the attributes episode, eod_exit,
    close_on_block_end.
    """
    dates = sorted(df['candle_open'].apply(lambda x: datetime.fromisoformat(x).date()).unique())

    for strategy in strategies:
        open_position = None

        for current_date in dates:
            bars = strategy.bars_for_date(current_date)
            if bars.empty:
                continue

            day_ticks = tick_loader.get_ticks_for_day(current_date)
            if day_ticks is None or day_ticks.empty:
                continue

            # A resting order dies with the session that armed it. Without this, an order left
            # armed at the end of one session survives into the next and fills at the open —
            # across the weekend gap that means a fill at a price the market never traded.
            strategy.reset_episode('new session')

            # News days block new entries only; a position already open is still walked to its
            # stop, target or session exit rather than left hanging.
            tradable_day = strategy.day_is_tradable(current_date)

            # A tick may only act on bars that have already closed. Bars are labelled by the
            # time they OPEN, so the bar labelled 10:05 spans [10:05, 10:10) and is complete
            # only at 10:10: the newest bar a tick at time T may use is the one labelled
            # T - 5min. searchsorted on the open labels puts a tick inside bar k-1, so the bar
            # that governs it is k-2 — see the pairing below. Tick stamps are nanosecond and
            # bar stamps coarser, so both are compared at nanosecond resolution.
            tick_times = day_ticks['datetime'].astype('datetime64[ns, UTC]')
            bar_edges = bars.index.tz_convert('UTC').as_unit('ns')
            slots = bar_edges.searchsorted(tick_times, side='left')

            last_tick = day_ticks.iloc[-1]

            for slot, (bar_time, bar) in enumerate(bars.iterrows()):
                if strategy.on_bar_close(bar_time, bar, open_position is not None) == 'BLOCK_END' \
                        and strategy.close_on_block_end:
                    backtest_engine.force_close_all(
                        strategy.ticker, strategy.strategy_id,
                        price=bar['close'], candle_time=bar_time.isoformat(),
                    )
                    open_position = None

                # Ticks that arrived after this bar closed and before the next one closes. This
                # bar spans [label, label+5min), so those ticks sit in the *next* bar's span,
                # which searchsorted numbered slot+2.
                following_ticks = day_ticks[slots == slot + 2]
                if following_ticks.empty:
                    continue

                for tick in following_ticks.itertuples(index=False):
                    if strategy.eod_exit is not None and tick.datetime.time() >= strategy.eod_exit:
                        break

                    if open_position is not None:
                        if backtest_engine.process_tick(
                            strategy.ticker, tick.price, tick.side,
                            tick_time=tick.datetime.isoformat(),
                        ):
                            open_position = None
                        continue

                    if not tradable_day:
                        continue

                    if not strategy.entry_tick_matches(tick.price):
                        continue

                    # Price reached the level; the window decides whether that touch becomes a
                    # trade. Either way the episode has had its one shot — a touch outside the
                    # window burns it rather than leaving an order to fire at the window open.
                    if not strategy.fill_allowed_at(tick.datetime):
                        strategy.mark_spent()
                        continue

                    # Fill at the resting level only while the tick is still on the near side of
                    # it; a tick that has already traded through takes the fill at its own price,
                    # since a gap through the level (a macro release, a session open) never
                    # offered the level itself. Stop and target shift by the same amount, so the
                    # risk stays the stop_atr the strategy was configured with rather than
                    # collapsing — or inverting — against a slipped entry.
                    episode = strategy.episode
                    fill_price = (min(episode.entry, tick.price) if episode.direction == 1
                                  else max(episode.entry, tick.price))
                    slippage = fill_price - episode.entry
                    open_position = backtest_engine.open_position(
                        strategy.ticker,
                        strategy.entry_side(),
                        entry=fill_price,
                        quantity=1,
                        stop_loss=episode.stop + slippage,
                        take_profit=episode.target + slippage,
                        strategy_id=strategy.strategy_id,
                        strategy_name=strategy.get_name(),
                        open_time=tick.datetime.isoformat(),
                    )
                    strategy.mark_filled()

                if open_position is not None and strategy.eod_exit is not None \
                        and following_ticks.iloc[-1].datetime.time() >= strategy.eod_exit:
                    backtest_engine.force_close_all(
                        strategy.ticker, strategy.strategy_id,
                        price=following_ticks.iloc[-1].price,
                        candle_time=following_ticks.iloc[-1].datetime.isoformat(),
                    )
                    open_position = None
                    strategy.reset_episode('EOD exit')

            if open_position is not None:
                backtest_engine.force_close_all(
                    strategy.ticker, strategy.strategy_id,
                    price=last_tick.price, candle_time=last_tick.datetime.isoformat(),
                )
                open_position = None
                strategy.reset_episode('end of day')

    return backtest_engine


def _run_bar_driven(strategies: list, backtest_engine: BacktestEngine) -> BacktestEngine:
    """
    Candle-only counterpart of _run_tick_driven, for tapes where no tick data exists.

    Same episode logic, same one-position-at-a-time discipline; the difference is resolution.
    Within a bar the order of events is unknown, so two conservative conventions apply:

      - a bar that spans both the stop and the target resolves as the stop (stop-first), the
        reading the original research used, so results stay comparable with its tables
      - an entry and its stop inside the same bar is therefore a loss, even though ticks might
        have shown the target first

    Bars come from strategy.bars, which prepare() has already built, so this works with either
    OHLC schema in the repo — the Dukascopy 'timestamp' export as well as the EOBI
    'candle_open' one — without a conversion layer.

    The strategy must provide the same interface _run_tick_driven expects, minus the tick-level
    hooks: bars_for_date, on_bar_close, entry_side, entry_tick_matches, fill_allowed_at,
    mark_filled, mark_spent, reset_episode, and episode / eod_exit / close_on_block_end.
    """
    for strategy in strategies:
        open_position = None

        for current_date in sorted({stamp.date() for stamp in strategy.bars.index}):
            bars = strategy.bars_for_date(current_date)
            if bars.empty:
                continue

            # A resting order dies with the session that armed it, exactly as in the tick runner.
            strategy.reset_episode('new session')
            tradable_day = strategy.day_is_tradable(current_date)

            # A bar is only usable once it has closed, so state comes from bar k while execution
            # happens on bar k+1. Acting on the same bar that produced the state would read its
            # high and low — including what price did before the level existed — and with a
            # target on the extreme that books wins off the bar's own high.
            previous = None
            for bar_time, bar in bars.iterrows():
                if previous is not None:
                    prev_time, prev_bar = previous
                    if strategy.on_bar_close(prev_time, prev_bar, open_position is not None) == 'BLOCK_END' \
                            and strategy.close_on_block_end:
                        backtest_engine.force_close_all(
                            strategy.ticker, strategy.strategy_id,
                            price=prev_bar['close'], candle_time=prev_time.isoformat(),
                        )
                        open_position = None
                previous = (bar_time, bar)

                if strategy.eod_exit is not None and bar_time.time() > strategy.eod_exit:
                    if open_position is not None:
                        backtest_engine.force_close_all(
                            strategy.ticker, strategy.strategy_id,
                            price=bar['open'], candle_time=bar_time.isoformat(),
                        )
                        open_position = None
                        strategy.reset_episode('EOD exit')
                    continue

                if open_position is not None:
                    if backtest_engine.process_bar(
                        strategy.ticker, bar['high'], bar['low'], bar_time=bar_time.isoformat(),
                    ):
                        open_position = None
                    continue

                episode = strategy.episode
                if episode is None:
                    continue

                # The bar reached the level if its extreme on the entry side traded through it.
                # That extreme is the price passed to the strategy, so the one-shot rule sees a
                # real touch rather than the level compared against itself.
                if not tradable_day:
                    continue

                touch = bar['low'] if episode.direction == 1 else bar['high']
                if not strategy.entry_tick_matches(touch):
                    continue

                if not strategy.fill_allowed_at(bar_time):
                    strategy.mark_spent()
                    continue

                # A bar that opened beyond the level never offered the level itself, so the fill
                # takes the open; stop and target move with it to keep the configured risk.
                fill_price = (min(episode.entry, bar['open']) if episode.direction == 1
                              else max(episode.entry, bar['open']))
                slippage = fill_price - episode.entry
                open_position = backtest_engine.open_position(
                    strategy.ticker,
                    strategy.entry_side(),
                    entry=fill_price,
                    quantity=1,
                    stop_loss=episode.stop + slippage,
                    take_profit=episode.target + slippage,
                    strategy_id=strategy.strategy_id,
                    strategy_name=strategy.get_name(),
                    open_time=bar_time.isoformat(),
                )
                strategy.mark_filled()

                # The same bar can resolve the trade, because the levels were already fixed
                # before it opened — stop-first if it spans both. This is the 12% of entries
                # where tick data would decide by chronology and bars cannot.
                if backtest_engine.process_bar(
                    strategy.ticker, bar['high'], bar['low'], bar_time=bar_time.isoformat(),
                ):
                    open_position = None

            if open_position is not None:
                last_time, last_bar = bars.index[-1], bars.iloc[-1]
                backtest_engine.force_close_all(
                    strategy.ticker, strategy.strategy_id,
                    price=last_bar['close'], candle_time=last_time.isoformat(),
                )
                open_position = None
                strategy.reset_episode('end of day')

    return backtest_engine


def run_backtest(
    df: pd.DataFrame,
    strategies: list,
    tick_loader: TickDataLoader,
    mode: BACKTEST_MODE = 'CONDITION_CLOSE',
    conflict_tp_ratio: float = 0.0,
    conflict_seed: int = 42,
) -> BacktestEngine:
    """
    Run a backtest over all strategies against the provided OHLC and tick data.

    Args:
        df: OHLC DataFrame, one row per minute candle.
        strategies: List of strategy instances to run simultaneously.
        tick_loader: Pre-loaded TickDataLoader instance.
        mode: 'SL_TP' — positions exit via SL/TP hits (ticks), with force_close as
              deadline safety net at session end.
              'CONDITION_CLOSE' — SL/TP are ignored entirely; positions always exit
              via force_close at session end. R metrics will be None for all trades.
              'TICK_DRIVEN' — bar-and-tick interleaved: the strategy manages its own state on
              each closed m5 bar and rests orders that ticks resolve. Allows many positions per
              day, one at a time. See _run_tick_driven.
              'BAR_DRIVEN' — the same episode logic resolved on bars alone, stop-first when a bar
              spans both levels. For tapes with no ticks; tick_loader is unused. See
              _run_bar_driven.
        conflict_tp_ratio: BAR_DRIVEN only. Share (0.0-1.0) of bars that span both the stop and
              the target to count as targets instead of stops. 0.0 keeps the conservative
              stop-first rule; higher values test how much a result depends on it. Bars that
              conflict are counted either way — see BacktestEngine.conflict_report().
        conflict_seed: Seed for that draw, so runs stay reproducible.
    """
    backtest_engine = BacktestEngine(conflict_tp_ratio=conflict_tp_ratio, conflict_seed=conflict_seed)
    current_positions = {strategy: None for strategy in strategies}
    traded_today = {strategy: None for strategy in strategies}

    for strategy in strategies:
        strategy.prepare(df)

    if mode == 'TICK_DRIVEN':
        return _run_tick_driven(df, strategies, tick_loader, backtest_engine)

    if mode == 'BAR_DRIVEN':
        return _run_bar_driven(strategies, backtest_engine)

    dates = sorted(df['candle_open'].apply(lambda x: datetime.fromisoformat(x).date()).unique())

    for current_date in dates:
        day_mask = df['candle_open'].apply(lambda x: datetime.fromisoformat(x).date()) == current_date
        day_df = df[day_mask]

        '''
        below: tick caching for start-end time windows to prevent duplicating calls for every strat with different parameetrs
        
        we might have different time windows and still properly load them for a given strats,
        but we won't duplicate operations on ticks data
        (which are super inefficient, as ticks dataset has 56M rows XD)
        '''
        ticks_cache: dict = {}
        for strategy in strategies:
            start = strategy.session_start()
            end = strategy.session_end()
            if start is not None:
                key = (start, end)
                if key not in ticks_cache:
                    ticks_cache[key] = tick_loader.get_session_ticks(current_date, start, end)

        for _, row in day_df.iterrows():
            t = datetime.fromisoformat(row['candle_open']).time()

            for strategy in strategies:
                start = strategy.session_start()
                end = strategy.session_end()
                is_rth = (start is None) or (start <= t <= end)
                session_ending = end is not None and t > end

                if session_ending and current_positions[strategy] is not None:
                    backtest_engine.force_close_all(
                        strategy.ticker,
                        strategy.strategy_id,
                        price=row['open'],
                        candle_time=row['candle_close'],
                    )
                    current_positions[strategy] = None
                    continue

                if is_rth and traded_today[strategy] != current_date and current_positions[strategy] is None:
                    signal = strategy.generate_signal(row, current_date)

                    if signal in ('BUY', 'SELL'):
                        entry_level = strategy.get_entry(row, current_date)
                        candle_open_time = datetime.fromisoformat(row['candle_open']).time()
                        candle_close_time = datetime.fromisoformat(row['candle_close']).time()

                        session_ticks = ticks_cache.get((start, end))
                        if session_ticks is None:
                            continue

                        candle_tick_time = session_ticks['datetime'].dt.time
                        candle_ticks = session_ticks[
                            (candle_tick_time >= candle_open_time) &
                            (candle_tick_time <= candle_close_time)
                        ]

                        entry_tick = None
                        entry_idx = None
                        for tick_row in candle_ticks.itertuples():
                            if _entry_tick_matches(tick_row.price, tick_row.side, signal, entry_level):
                                entry_tick = tick_row
                                entry_idx = tick_row.Index
                                break

                        if entry_tick is None:
                            continue

                        sl = strategy.get_sl(row, current_date) if mode == 'SL_TP' else None
                        tp = strategy.get_tp(row, current_date) if mode == 'SL_TP' else None

                        backtest_engine.open_position(
                            strategy.ticker,
                            signal,
                            entry=strategy.get_entry(row, current_date),
                            quantity=1,
                            stop_loss=sl,
                            take_profit=tp,
                            strategy_id=strategy.strategy_id,
                            strategy_name=strategy.get_name(),
                            open_time=entry_tick.datetime.isoformat(),
                        )
                        current_positions[strategy] = True
                        traded_today[strategy] = current_date

                        if mode == 'SL_TP':
                            remaining_ticks = session_ticks.loc[entry_idx + 1:]
                            for tick_row in remaining_ticks.itertuples(index=False):
                                newly_closed = backtest_engine.process_tick(
                                    strategy.ticker,
                                    tick_row.price,
                                    tick_row.side,
                                    tick_time=tick_row.datetime.isoformat(),
                                )
                                if newly_closed:
                                    current_positions[strategy] = None
                                    break

        for strategy in strategies:
            if current_positions[strategy] is not None:
                backtest_engine.force_close_all(
                    strategy.ticker,
                    strategy.strategy_id,
                    price=day_df.iloc[-1]['close'],
                    candle_time=day_df.iloc[-1]['candle_close'],
                )
                current_positions[strategy] = None

    return backtest_engine


if __name__ == '__main__':

    setup_logging()



#LPP STRAT BELOW W/ TICK EOBI

    # # --- FDAX ---
    # fdax_data = DataLoader('data/FDAX_M1_OHLC.csv').load_data()
    # fdax_tick_loader = TickDataLoader(
    #     'data/FDAX_trades_raw.csv',
    #     timestamp_col='ts_recv_berlin',
    #     timezone='Europe/Berlin',
    # )
    # fdax_tick_loader.load_and_index()

    # fdax_strategies = [
    #     LPPStrategy('FDAX', 'SELL', 'LS2_LS1_025', 'LS2_LS1_050', 'LS3'),         # S10
    #     LPPStrategy('FDAX', 'SELL', 'LS2_LS1_025', 'LS2_LS1_075', 'LS3_LS2_075'), # S11
    # ]
    # fdax_engine = run_backtest(fdax_data, fdax_strategies, fdax_tick_loader, mode='SL_TP')
    # print(fdax_engine)
    # fdax_engine.strategy_report()




#TICK EOBI SECTION BELOW
'''    # --- NQ ---
    nq_data = DataLoader('data/NQ_M1_OHLC.csv').load_data()

    # --- NQ, EMA band regime (TICK_DRIVEN: many trades a day, one position at a time) ---
    # The whole tape is needed, not just RTH: a bull/bear block runs around the clock, and the
    # extreme a correction is measured from can form at any hour.
    nq_tick_loader = TickDataLoader(
        'data/NQ_trades_raw.csv',
        timestamp_col='ts_recv_et',
        timezone='America/New_York',
        chunk_size=4_000_000,          # the 7.6 GB tape does not fit in RAM in one pass
        # Narrow with start_date / end_date while iterating on parameters; the full tape is
        # 2025-09-15 to 2026-05-03 and takes a few minutes to index.
    )
    nq_tick_loader.load_and_index_chunked()

    # entry_atr / stop_atr / target_atr are all 1.0: the entry rests one ATR below the extreme
    # in a bull block (above it in a bear block), the stop sits one ATR beyond the entry, and the
    # target is one ATR back — which lands exactly on the extreme, the deepest target §5.2 allows.
    regime_strategies = [
        
        EmaRegimeStrategy('NQ', side='SELL', entry_atr=5, stop_atr=3, target_atr=7,
                          entry_window=(time(3, 0), time(5, 0)), eod_exit=time(9, 0),
                          name='EMA-Regime NQ SELL EU 03-05 entry 5, st3-7 kaganiec 9'),
        
        
        EmaRegimeStrategy('NQ', side='BUY', entry_atr=5, stop_atr=3, target_atr=7,
                          entry_window=(time(3, 0), time(5, 0)), eod_exit=time(9, 0),
                          name='EMA-Regime NQ BUY EU 03-05 entry 5, st3-7 kaganiec 9'),
        
        
        
        
        EmaRegimeStrategy('NQ', side='SELL', entry_atr=5, stop_atr=3, target_atr=7,
                    entry_window=(time(10, 0), time(12, 0)), eod_exit=time(16, 0),
                    name='EMA-Regime NQ SELL RTH 10-12 entry 1, st3-7 kaganiec 16'),
        
        EmaRegimeStrategy('NQ', side='BUY', entry_atr=5, stop_atr=3, target_atr=7,
                    entry_window=(time(10, 0), time(12, 0)), eod_exit=time(16, 0),
                    name='EMA-Regime NQ BUY RTH 10-12 entry 1, st3-7 kaganiec 16'),
        
    
        
    ]
    regime_engine = run_backtest(nq_data, regime_strategies, nq_tick_loader, mode='TICK_DRIVEN')
    print(regime_engine)
    regime_engine.strategy_report()'''





#-----------------------------------------------------------------------
    
    # NAS100 CFD (Dukascopy m5), no ticks
    
# cfd_data = DataLoader('data/NQ_M5_OHLC.csv').load_data()   # timestamp,open,high,low,close,volume

# # News filter: pass this to any strategy below. Without it every day trades.
# news = NewsCalendar('data/news_days.csv')# events=('CPI','NFP','FOMC') to narrow
# news.load()

# cfd_strategies = [
# EmaRegimeStrategy('NAS100', side='SELL', entry_atr=1, stop_atr=1, target_atr=1,
#                 entry_window=(time(3, 0), time(5, 0)), eod_exit=time(9, 0),
#                 news_calendar=news,          # omit to trade every day
#                 trade_news_days=False,       # True = trade news days instead of skipping them
#                 name='CFD SELL EU 03-05 e1 st11'),
# EmaRegimeStrategy('NAS100', side='BUY', entry_atr=2, stop_atr=1, target_atr=1,
#                 entry_window=(time(3, 0), time(5, 0)), eod_exit=time(9, 0),
#                 news_calendar=news,          # omit to trade every day
#                 trade_news_days=False,       # True = trade news days instead of skipping them
#                 name='CFD BUY EU 03-05 e2 st11'),

# EmaRegimeStrategy('NAS100', side='SELL', entry_atr=3, stop_atr=2, target_atr=3,
#                 entry_window=(time(3, 0), time(5, 0)), eod_exit=time(9, 0),
#                 news_calendar=news,          # omit to trade every day
#                 trade_news_days=False,       # True = trade news days instead of skipping them
#                 name='CFD SELL EU 03-05 e3 st23'),
# EmaRegimeStrategy('NAS100', side='BUY', entry_atr=2, stop_atr=1, target_atr=2,
#                 entry_window=(time(3, 0), time(5, 0)), eod_exit=time(9, 0),
#                 news_calendar=news,          # omit to trade every day
#                 trade_news_days=False,       # True = trade news days instead of skipping them
#                 name='CFD BUY EU 03-05 e2 st12'),




# EmaRegimeStrategy('NAS100', side='SELL', entry_atr=2.5, stop_atr=0.5, target_atr=1,
#                 entry_window=(time(10, 0), time(12, 0)), eod_exit=time(16, 0),
#                 news_calendar=news,          # omit to trade every day
#                 trade_news_days=False,       # True = trade news days instead of skipping them
#                 name='CFD SELL RTH 10-12 e2.5 st0.5-1'),
# EmaRegimeStrategy('NAS100', side='BUY', entry_atr=1.5, stop_atr=1, target_atr=1.5,
#                 entry_window=(time(10, 0), time(12, 0)), eod_exit=time(16, 0),
#                 news_calendar=news,          # omit to trade every day
#                 trade_news_days=False,       # True = trade news days instead of skipping them
#                 name='CFD BUY RTH 10-12 e1.5 st1-1.5'),

# EmaRegimeStrategy('NAS100', side='SELL', entry_atr=4, stop_atr=0.5, target_atr=0.75,
#                 entry_window=(time(10, 0), time(12, 0)), eod_exit=time(16, 0),
#                 news_calendar=news,          # omit to trade every day
#                 trade_news_days=False,       # True = trade news days instead of skipping them
#                 name='CFD SELL RTH 10-12 e4 st0.5-0.75'),
# EmaRegimeStrategy('NAS100', side='BUY', entry_atr=2, stop_atr=1, target_atr=2,
#                 entry_window=(time(10, 0), time(12, 0)), eod_exit=time(16, 0),
#                 news_calendar=news,          # omit to trade every day
#                 trade_news_days=False,       # True = trade news days instead of skipping them
#                 name='CFD BUY RTH 10-12 e2 st12'),
# ]

# # tick_loader is unused in BAR_DRIVEN, hence None.
# # conflict_tp_ratio: share of bars spanning BOTH stop and target to count as target (0.0 = stop-first).
# cfd_engine = run_backtest(cfd_data, cfd_strategies, None, mode='BAR_DRIVEN', conflict_tp_ratio=0.0)
# print(cfd_engine)
# cfd_engine.strategy_report()
# print(cfd_engine.conflict_report())   # {'conflicted_bars': n, 'counted_as_target': n, ...}
# cfd_engine.export_trades('out/cfd_trades.csv')

#___________________________________________________

# Equity runs off the trades frame, so it can be re-simulated without redoing the backtest.
# risk_per_trade takes a dict keyed by strategy_name for per-strategy weights (0.0 drops one).
equity = EquitySimulator('out/cfd_trades.csv', r_value_usd=100, risk_per_trade=1.0,
                         max_open_risk=3.0, starting_equity=10_000)
equity.report(log_to='out/backtest_log.csv', log_md='out/backtest_log.md',   # csv to query, md to read
              label='cfd 8 strats cap3')

# The frames behind that report, to look closer or plot:
# print(equity.curve.tail(20))          # per-trade equity, peak, drawdown_usd, drawdown_pct
# print(equity.by_strategy())           # per strategy: trades, total_r, expectancy_r, win rate
# print(equity.monthly_returns())       # per month: trades, pnl_r, pnl_usd
# equity.curve['equity'].plot()         # needs matplotlib

# Monte Carlo picks its resampling method from the dependence it measures; pass method= to force
# one ('shuffle' assumes independent trades and understates drawdown when they cluster).
mc = MonteCarlo(equity, r_value_usd=100, starting_equity=10_000, simulations=5_000)
mc.report()                             # prints everything; returns None
# print(mc.independence_report())       # which method the data supports, and why
# print(mc.run('day_bootstrap').head()) # one row per simulated path
# print(mc.risk_of_ruin())              # chance of falling X% below the starting balance
# print(mc.drop_best())                 # total without the best trades / best month


    
    #BUCKET STRATEGY
    
    # nq_strategies = [
    #     # LPPStrategy('NQ', 'SELL', 'LS2_LS1_025', 'LS2_LS1_050', 'LS3',
    #     #             premarket_start=time(9, 30), premarket_end=time(10, 30),
    #     #             session_start=time(10, 30), session_end=time(16, 0)),
    #     BucketStrategy(
    #         ticker = 'NQ',
    #         side = 'BUY',
    #         min_delta = 0,
    #         bucket_start = time(9, 30),
    #         bucket_end = time(9, 45),
    #         tp_candle_end = time(10, 0)
    #     )
    # ]
    # nq_engine = run_backtest(nq_data, nq_strategies, nq_tick_loader, mode='SL_TP')
    # print(nq_engine)
    # nq_engine.strategy_report()
