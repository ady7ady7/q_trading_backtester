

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
from strategies.vwap_strategy import VwapStrategy
from strategies.lpp_strategy import LPPStrategy
from strategies.bucket_strategy import BucketStrategy
from strategies.ema_regime_strategy import EmaRegimeStrategy

BACKTEST_MODE = Literal['SL_TP', 'CONDITION_CLOSE', 'TICK_DRIVEN']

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

            # Ticks are grouped under the m5 bar they belong to, so a bar's state is applied only
            # to the ticks that follow its close. Tick stamps are nanosecond and bar stamps are
            # coarser, so both are compared at nanosecond resolution.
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

                # Ticks that arrived after this bar closed and before the next one closes.
                following_ticks = day_ticks[slots == slot + 1]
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


def run_backtest(
    df: pd.DataFrame,
    strategies: list,
    tick_loader: TickDataLoader,
    mode: BACKTEST_MODE = 'CONDITION_CLOSE',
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
    """
    backtest_engine = BacktestEngine()
    current_positions = {strategy: None for strategy in strategies}
    traded_today = {strategy: None for strategy in strategies}

    for strategy in strategies:
        strategy.prepare(df)

    if mode == 'TICK_DRIVEN':
        return _run_tick_driven(df, strategies, tick_loader, backtest_engine)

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

    # --- NQ ---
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
        
        EmaRegimeStrategy('NQ', side='SELL', entry_atr=1.5, stop_atr=1, target_atr=1.5,
                          entry_window=(time(3, 0), time(5, 0)), eod_exit=time(9, 0),
                          name='EMA-Regime NQ SELL EU 03-05 entry 1.5, st1full kaganiec 9'),
        
        
        EmaRegimeStrategy('NQ', side='SELL', entry_atr=3, stop_atr=2, target_atr=3,
                          entry_window=(time(3, 0), time(5, 0)), eod_exit=time(9, 0),
                          name='EMA-Regime NQ SELL EU 03-05 entry 3, st2-3 kaganiec 9'),
        
        
        EmaRegimeStrategy('NQ', side='SELL', entry_atr=4, stop_atr=2, target_atr=2,
                    entry_window=(time(10, 0), time(12, 0)), eod_exit=time(16, 0),
                    name='EMA-Regime NQ SELL RTH 10-12 entry 4, st2-2 kaganiec 16'),
        
        EmaRegimeStrategy('NQ', side='SELL', entry_atr=5, stop_atr=2, target_atr=3,
                    entry_window=(time(10, 0), time(12, 0)), eod_exit=time(16, 0),
                    name='EMA-Regime NQ SELL RTH 10-12 entry 5, st2-3 kaganiec 16'),
        
        
        #'''Poniższe testowane 14.09 na wrześniu 2025 - kwietniu 2026 tick DB'''
        EmaRegimeStrategy('NQ', side='BUY', entry_atr=2.0, stop_atr=1.0, target_atr=1.0,
                          entry_window=(time(3, 0), time(5, 0)), eod_exit=time(9, 0),
                          name='EMA-Regime NQ BUY EU 03-05 entry 2, st11 kaganiec 9'),
        
        
        
        # EmaRegimeStrategy('NQ', side='BUY', entry_atr=2.0, stop_atr=1.0, target_atr=1.0,
        #                   entry_window=(time(10, 0), time(12, 0)), eod_exit=time(16, 0),
        #                   name='EMA-Regime NQ BUY RTH 10-12 entry 2, st11'),
        
        
        EmaRegimeStrategy('NQ', side='BUY', entry_atr=2.0, stop_atr=1.0, target_atr=2.0,
                          entry_window=(time(3, 0), time(5, 0)), eod_exit=time(16, 0),
                          name='EMA-Regime NQ BUY EU 03-05 entry 2, st1full kaganiec 9'),
        # EmaRegimeStrategy('NQ', side='BUY', entry_atr=2.0, stop_atr=1.0, target_atr=2.0,
        #                   entry_window=(time(10, 0), time(12, 0)), eod_exit=time(16, 0),
        #                   name='EMA-Regime NQ BUY RTH 10-12 entry 2, st1full'),
        
        
        # EmaRegimeStrategy('NQ', side='BUY', entry_atr=1.5, stop_atr=1.0, target_atr=1.5,
        #                   entry_window=(time(10, 0), time(12, 0)), eod_exit=time(16, 0),
        #                   name='EMA-Regime NQ BUY RTH 10-12 entry 1.5, st1full'),
        EmaRegimeStrategy('NQ', side='BUY', entry_atr=1.5, stop_atr=1.0, target_atr=1.5,
                          entry_window=(time(3, 0), time(5, 0)), eod_exit=time(9, 0),
                          name='EMA-Regime NQ BUY EU 03-05 entry 1.5, st1full kaganiec 9'),
        
        
        # EmaRegimeStrategy('NQ', side='BUY', entry_atr=1.25, stop_atr=0.5, target_atr=1.25,
        #                   entry_window=(time(10, 0), time(12, 0)), eod_exit=time(16, 0),
        #                   name='EMA-Regime NQ BUY RTH 10-12 entry 1.25, st0.5 full'),
        EmaRegimeStrategy('NQ', side='BUY', entry_atr=1.5, stop_atr=0.5, target_atr=1.5,
                          entry_window=(time(3, 0), time(5, 0)), eod_exit=time(9, 0),
                          name='EMA-Regime NQ BUY EU 03-05 entry 1.5, st0.5 full kaganiec 9'),
        
        
        
        # EmaRegimeStrategy('NQ', side='SELL', entry_atr=1.25, stop_atr=0.5, target_atr=1.25,
        #                   entry_window=(time(10, 0), time(12, 0)), eod_exit=time(16, 0),
        #                   name='EMA-Regime NQ SELL RTH 10-12 entry 1.25, st0.5 full'),
        
        

        
        # Both windows carry a similar mix of blocks (bull ~42%, bear ~27%), so neither is
        # one-directional by nature. Add these to cover the short side of the same two windows:
        EmaRegimeStrategy('NQ', side='SELL', entry_atr=1.0, stop_atr=1.0, target_atr=1.0,
                          entry_window=(time(3, 0), time(5, 0)), eod_exit=time(9, 0),
                          name='EMA-Regime NQ SELL EU 03-05 entry 1 st11 kaganiec 9'),
        # EmaRegimeStrategy('NQ', side='SELL', entry_atr=1.0, stop_atr=1.0, target_atr=1.0,
        #                   entry_window=(time(10, 0), time(12, 0)), eod_exit=time(16, 0),
        #                   name='EMA-Regime NQ SELL RTH 10-12'),
    ]
    regime_engine = run_backtest(nq_data, regime_strategies, nq_tick_loader, mode='TICK_DRIVEN')
    print(regime_engine)
    regime_engine.strategy_report()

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
