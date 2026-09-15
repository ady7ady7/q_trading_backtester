import random
from typing import List
from datetime import datetime
from typing import Optional
import logging
from engine.position import Position
from engine.trade import Trade
from engine.position_manager import PositionManager


logger = logging.getLogger(__name__)


class BacktestEngine:
    '''
    This module is used as the main orchestrator for integrating other modules and handling our strategy backtesting in one place.
    As of now it's connected with few other modules:

    - Position - simulates 'open' positions, assigns unique position_id and potentially triggers closing positions
    - PositionManager - similar as above, yet it manages multiple positions and logs them, the rest is the same
    - Trade - manages CLOSED positions, after a given position is triggered as closed, a Trade object is created based on the relevant attributes

    The current structure of the flow is quite clear, and in the end it should allow me to test multiple strategies and their performance if they were launched simultaneously.
    This is and always was the MAIN goal of creating this project, and we're not far from that.

    The current methods of the BacktestEngine:

    - open_position(self, ticker, side, entry, quantity, stop_loss, take_profit) -> returns a Position object + appends it to the position manager
    - process_price(self, ticker: str, current_price: float) -> returns a list of closed trades for a given ticker,
    based on the processed price, automatically creates trade objects for every closed trade and appends them to self.completed_trades list.
    
    - trades_by_strategy @26.02.26 - method used to group all trades based on their strategy for reporting, so we can see how different strats perform
    - strategy_report  @26.02.26 - self explanatory, reporting method for strategies

    Read-only properties:
    win_rate 
    total_pnl

    These are self-explanatory.

    Updated on 23.02.2026 (added this module-level docstring)
    '''
    
    def __init__(self, conflict_tp_ratio: float = 0.0, conflict_seed: Optional[int] = 42):
        """
        Args:
            conflict_tp_ratio: Share (0.0-1.0) of conflicted bars — those spanning both the stop
                and the target — to count as targets instead of stops. 0.0, the default, keeps
                the conservative stop-first rule. Only affects bar-resolved runs; tick data
                decides these by chronology and never consults it.
            conflict_seed: Seed for that draw, so a run is reproducible and parameter changes can
                be compared without sampling noise. Pass None for an unseeded draw; vary the seed
                deliberately to generate scenarios.
        """
        if not 0.0 <= conflict_tp_ratio <= 1.0:
            raise ValueError(f'conflict_tp_ratio must be between 0.0 and 1.0, got {conflict_tp_ratio}')

        self.position_manager = PositionManager()
        self.completed_trades: List[Trade] = []
        self.conflict_tp_ratio = conflict_tp_ratio
        self.conflict_seed = conflict_seed
        self.conflicted_bars = 0
        self.conflicts_given_target = 0
        self._conflict_rng = random.Random(conflict_seed)
        self._win_rate = 0
        self._total_pnl = 0
        
        
    def __str__(self) -> str:
        """
        Return a summary like:
        BacktestEngine: 2 open | 3 closed | PnL: $1500.00
        """
        
        return f'{__class__.__name__}: {(self.position_manager.get_position_count())} open | {len(self.completed_trades)} closed | PnL: ${self.total_pnl}'
    
    def __repr__(self):
        return self.__str__()
        
        
    def open_position(self, 
                      ticker, 
                      side, 
                      entry, 
                      quantity, 
                      stop_loss, 
                      take_profit, 
                      strategy_id: Optional[str] = None, 
                      strategy_name: Optional[str] = None,
                      open_time: Optional[str] = None
                      ) -> Position:
        """
        Open a new position and add to manager.
        
        Args:
        ticker: str,
        side: str,
        entry_price: float, 
        quantity: float, 
        stop_loss: Optional[float] = None,
        take_profit: Optional[float] = None
        

        Returns:
            The created Position object
        """
        
        position = Position(ticker, side, entry, quantity, stop_loss, take_profit, strategy_id, strategy_name, open_time)
        self.position_manager.add_position(position)
        logger.info(f'@Strategy {position.strategy_name}: {position.strategy_id} Position {position.position_id}: {position.side} {position.ticker} @ {entry}')
        return position
        
    
    def process_price(self, ticker: str, current_price: float, candle_time: Optional[str] = None) -> List[Trade]:

        """
        Check all positions for a given ticker and given price.
        Close any that hit SL/TP and convert to Trade objects.

        Args:
        - ticker: str
        - current_price: float
        - candle_time: Optional[str]

        Returns:
            List of newly closed trades (empty if none closed)
        """

        closed_positions = self.position_manager.close_triggered_positions(ticker, current_price)
        logger.debug(f'Processing price for {ticker} at ${current_price}')
        newly_closed_trades = []
        for position in closed_positions:
            trade = Trade(
                          position[0].position_id,
                          position[0].ticker,
                          position[0].side,
                          position[0].entry_price,
                          current_price,
                          position[0].quantity,
                          stop_loss = position[0].stop_loss,
                          take_profit = position[0].take_profit,
                          exit_reason = position[1],
                          strategy_id = position[0].strategy_id,
                          strategy_name = position[0].strategy_name,
                          entry_time = position[0].open_time,
                          exit_time = candle_time,
                          )
            logger.info(f'@Strategy {position[0].strategy_id}, {position[0].strategy_name} || Position {trade.position_id} @ {position[0].ticker} closed with {trade.pnl} as a {position[1]}')
            newly_closed_trades.append(trade)
            self.completed_trades.append(trade)
            
        return newly_closed_trades
    
    def trades_by_strategy(self) -> dict[str, list[Trade]]:
        '''Method used to filter trades based on their strategy - it can be called explicitly and/or its return may be eventually added to Class attributes, 
        but for now it just returns the dict, and we will use it in strategy_report without adding extra Class attributes
        
        Args:
        None - we use the self.completed_trades from our Class instance
        
        Returns:
        A dict where each strategy_id represents a key, and its trades are represented as a list.
        
        e.g 
        
        {'432': [Trade(position_id='957d8746-f5c1-4c9e-93df-2342e2a316d6', ticker='EURUSD', side='BUY', entry_price=105.6, exit_price=104.2, quantity=10000, pnl=-14000.00, exit_reason='still open', strategy_id='432', strategy_name='Super XD'), 
        Trade(position_id='e14c1475-c77b-4683-90cd-fda6946f42dd', ticker='EURUSD', side='SELL', entry_price=105.6, exit_price=104.2, quantity=10000, pnl=14000.00, exit_reason='still open', strategy_id='432', strategy_name='Super XD')]}
        '''
        
        if not self.completed_trades:
            logger.info(f'There are no completed trades in self.completed_trades, and we cannot proceed with filtering them by the strategy.')
            return None
        else:
            strategies_set = set([(trade.strategy_id, trade.strategy_name) for trade in self.completed_trades])
            completed_trades_by_strategy = {}
            for strategy in strategies_set:
                filtered_trades = [trade for trade in self.completed_trades if trade.strategy_id == strategy[0]]
                completed_trades_by_strategy[strategy] = filtered_trades
            return completed_trades_by_strategy
        
    
    TRADE_COLUMNS = [
        'position_id', 'strategy_id', 'strategy_name', 'ticker', 'side',
        'entry_time', 'exit_time', 'entry_date', 'duration_min',
        'entry_price', 'exit_price', 'quantity',
        'stop_loss', 'take_profit', 'risk_points',
        'pnl', 'r_multiple', 'return_percent', 'risk_reward_ratio',
        'exit_reason', 'is_winner', 'was_conflicted',
    ]

    def trades_dataframe(self) -> 'pd.DataFrame':
        """
        Return every completed trade as one row, sorted by entry time.

        This is the hand-off point between running a backtest and analysing one: equity
        simulation, Monte Carlo and any per-day filtering read this frame rather than walking
        Trade objects. Timestamps are parsed to tz-aware datetimes, and `entry_date` is the
        exchange-local date of the entry, which is what day-level grouping and news-day filters
        key on.

        `r_multiple`, `risk_reward_ratio` and `risk_points` are NaN for trades that carried no
        stop (CONDITION_CLOSE mode) — that is by design, not missing data.

        Returns:
            DataFrame with TRADE_COLUMNS. Empty (but with those columns) if nothing traded,
            so downstream code can rely on the shape.
        """
        import pandas as pd

        if not self.completed_trades:
            logger.info('No completed trades to export.')
            return pd.DataFrame(columns=self.TRADE_COLUMNS)

        df = pd.DataFrame([trade.to_dict() for trade in self.completed_trades])

        for column in ('entry_time', 'exit_time'):
            df[column] = pd.to_datetime(df[column], format='ISO8601', utc=True)

        # Reporting is done in exchange-local terms. The recorded offset varies across a DST
        # change, so each timestamp keeps its own — converting the column to one fixed offset
        # would shift every winter trade by an hour and move late-night entries onto the wrong
        # calendar date, which is exactly what entry_date and news-day filters key on.
        df['entry_date'] = self._local_dates(df['entry_time'])
        df['duration_min'] = (df['exit_time'] - df['entry_time']).dt.total_seconds() / 60

        return df.sort_values('entry_time').reset_index(drop=True)[self.TRADE_COLUMNS]

    def _local_dates(self, utc_times: 'pd.Series') -> list:
        """
        Exchange-local calendar date of each timestamp, honouring the offset it was recorded with.

        Each trade's ISO string carries the offset in force at that moment, so EST and EDT trades
        resolve correctly; a single tz_convert could not, because a fixed offset does not know
        about the DST change.
        """
        from datetime import datetime as _datetime

        dates = []
        for trade, utc_time in zip(self.completed_trades, utc_times):
            stamp = trade.entry_time
            try:
                dates.append(_datetime.fromisoformat(stamp).date() if stamp else utc_time.date())
            except ValueError:
                dates.append(utc_time.date())
        return dates

    def export_trades(self, file_path: str) -> 'pd.DataFrame':
        """
        Write the trades DataFrame to CSV and return it.

        Args:
            file_path: Destination path, e.g. 'out/trades.csv'.
        """
        from pathlib import Path

        df = self.trades_dataframe()
        destination = Path(file_path)
        if destination.parent != Path('.'):
            destination.parent.mkdir(parents=True, exist_ok=True)
        df.to_csv(destination, index=False)
        logger.info(f'Exported {len(df)} trades to {destination}')
        return df

    def process_tick(self, ticker: str, price: float, side: str, tick_time: Optional[str] = None) -> list:
        """
        Process a single tick against all open positions for a given ticker.

        Uses bid/ask side semantics to resolve SL/TP:
          - BUY position  SL: 'A' tick (aggressive seller) at price <= stop_loss
          - BUY position  TP: 'B' tick (aggressive buyer)  at price >= take_profit
          - SELL position SL: 'B' tick (aggressive buyer)  at price >= stop_loss
          - SELL position TP: 'A' tick (aggressive seller) at price <= take_profit

        Args:
            ticker: Instrument symbol.
            price: Tick price.
            side: 'B' (aggressive buyer) or 'A' (aggressive seller).
            tick_time: ISO timestamp string of the tick, used as exit_time on the trade.

        Returns:
            List of newly closed Trade objects (empty if none closed).
        """
        newly_closed: list = []
        triggered = []

        for position in list(self.position_manager.positions):
            if position.ticker != ticker:
                continue

            exit_reason: Optional[str] = None

            if position.side == 'BUY':
                if side == 'A' and price <= position.stop_loss:
                    exit_reason = 'Buy SL hit'
                elif side == 'B' and price >= position.take_profit:
                    exit_reason = 'Buy TP hit'
            elif position.side == 'SELL':
                if side == 'B' and price >= position.stop_loss:
                    exit_reason = 'Sell SL hit'
                elif side == 'A' and price <= position.take_profit:
                    exit_reason = 'Sell TP hit'

            if exit_reason:
                triggered.append((position, exit_reason))

        for position, exit_reason in triggered:
            self.position_manager.remove_position(position)
            trade = Trade(
                position.position_id,
                position.ticker,
                position.side,
                position.entry_price,
                price,
                position.quantity,
                stop_loss=position.stop_loss,
                take_profit=position.take_profit,
                exit_reason=exit_reason,
                strategy_id=position.strategy_id,
                strategy_name=position.strategy_name,
                entry_time=position.open_time,
                exit_time=tick_time,
            )
            logger.info(
                f'@Strategy {position.strategy_id}, {position.strategy_name} || '
                f'Position {trade.position_id} @ {position.ticker} closed at {price} ({side} tick) as {exit_reason}'
            )
            newly_closed.append(trade)
            self.completed_trades.append(trade)

        return newly_closed

    def process_bar(self, ticker: str, high: float, low: float, bar_time: Optional[str] = None) -> List[Trade]:
        """
        Resolve open positions against one bar, filling at the level rather than at a bar price.

        The bar-data counterpart of process_tick. A position that the bar resolves exits at its
        own stop or target, because that is the price the resting order would have been filled
        at; the bar's high and low only say whether the level was reached. Stop-first applies
        when a bar spans both — see Position.should_close_bar.

        Args:
            ticker: Instrument symbol.
            high: Bar high.
            low: Bar low.
            bar_time: Timestamp of the bar, used as exit_time on the trade.

        Returns:
            List of newly closed Trade objects (empty if none closed).
        """
        newly_closed: List[Trade] = []
        triggered = []

        for position in list(self.position_manager.positions):
            if position.ticker != ticker:
                continue
            resolved, reason, conflicted = position.bar_outcome(high, low)
            if not resolved:
                continue

            if conflicted:
                self.conflicted_bars += 1
                if self._resolve_conflict_as_target():
                    self.conflicts_given_target += 1
                    reason = reason.replace('SL', 'TP')

            triggered.append((position, reason, conflicted))

        for position, exit_reason, conflicted in triggered:
            self.position_manager.remove_position(position)
            exit_price = position.stop_loss if 'SL' in exit_reason else position.take_profit
            trade = Trade(
                position.position_id,
                position.ticker,
                position.side,
                position.entry_price,
                exit_price,
                position.quantity,
                stop_loss=position.stop_loss,
                take_profit=position.take_profit,
                exit_reason=exit_reason,
                strategy_id=position.strategy_id,
                strategy_name=position.strategy_name,
                entry_time=position.open_time,
                exit_time=bar_time,
            )
            # Flagged on the trade so trades_dataframe can report which results rest on an
            # assumption rather than on an unambiguous bar.
            trade.was_conflicted = conflicted
            logger.info(
                f'@Strategy {position.strategy_id}, {position.strategy_name} || '
                f'Position {trade.position_id} @ {position.ticker} closed at {exit_price} '
                f'(bar {low}-{high}) as {exit_reason}'
                f'{" [CONFLICTED BAR]" if conflicted else ""}'
            )
            newly_closed.append(trade)
            self.completed_trades.append(trade)

        return newly_closed

    def _resolve_conflict_as_target(self) -> bool:
        """
        Decide whether one conflicted bar counts as a target instead of a stop.

        Off by default: a bar spanning both levels resolves as the stop, which is the
        conservative reading and keeps results comparable with the original research. Turning it
        on trades that conservatism for an assumption about a distribution nobody observed —
        note that within a bar the order is not a coin flip, since an entry taken on the way
        toward the stop reaches the nearer level first, so a ratio of 0.5 is not a neutral
        choice. Treat it as a sensitivity knob, not a correction.
        """
        if self.conflict_tp_ratio <= 0:
            return False
        return self._conflict_rng.random() < self.conflict_tp_ratio

    def conflict_report(self) -> dict:
        """
        Counts of bars that could not decide between stop and target on their own.

        Returns:
            Dict with the number of conflicted bars, how many were counted as targets, and the
            configured ratio — the raw material for judging how much a bar-resolved result
            depends on the stop-first assumption.
        """
        return {
            'conflicted_bars': self.conflicted_bars,
            'counted_as_target': self.conflicts_given_target,
            'counted_as_stop': self.conflicted_bars - self.conflicts_given_target,
            'conflict_tp_ratio': self.conflict_tp_ratio,
            'conflict_seed': self.conflict_seed,
        }

    def force_close_all(self, ticker: str, strategy_id: str, price: float, candle_time: Optional[str] = None) -> None:
        '''Force close all open positions on a given ticker'''
        filtered_positions = [position for position in self.position_manager.positions if (ticker == position.ticker and position.strategy_id == strategy_id)]
        for position in filtered_positions:
            trade = Trade(
                          position.position_id,
                          position.ticker, 
                          position.side, 
                          position.entry_price,
                          price, 
                          position.quantity,
                          stop_loss = position.stop_loss,
                          take_profit = position.take_profit,
                          exit_reason = 'forced close',
                          strategy_id = position.strategy_id,
                          strategy_name = position.strategy_name,
                          entry_time = position.open_time,
                          exit_time = candle_time
                          )
            logger.info(f'@Strategy {position.strategy_id}, {position.strategy_name} || Position {trade.position_id} @ {position.ticker} closed with {trade.pnl} as a forced close')
            self.completed_trades.append(trade)
            self.position_manager.remove_position(position)
            
    
        
    def strategy_report(self):
        '''Method used to call trades_by_strategy method to get filtered trades and print out a report with stats for every strategy and portfolio total'''
        
        trades_filtered_by_strategy = self.trades_by_strategy()
        for strategy in trades_filtered_by_strategy:
            total_pnl = round(sum([trade.pnl for trade in trades_filtered_by_strategy[strategy]]), 2)
            win_rate = Trade.calculate_win_rate(trades_filtered_by_strategy[strategy])
            r_values = [trade.r_multiple for trade in trades_filtered_by_strategy[strategy] if trade.r_multiple is not None]
            avg_r_str = f'{sum(r_values) / len(r_values):.2f}R' if r_values else 'N/A'
            print(f'''{3* '-'} {strategy[1]} (ID: {strategy[0]}) {3* '-'}

                  Trades: {len(trades_filtered_by_strategy[strategy])}
                  Win Rate: {win_rate}%
                  Total PnL: ${total_pnl:.2f}
                  Avg R: {avg_r_str}

                  ''')
        print(f'''{3* '-'} PORTFOLIO TOTAL  {3* '-'}
                  
                  Trades: {len(self.completed_trades)}
                  Win Rate: {self.win_rate}%
                  Total PnL: ${self.total_pnl}
                  Avg R: {(lambda r: f'{sum(r)/len(r):.2f}R' if r else 'N/A')([t.r_multiple for t in self.completed_trades if t.r_multiple is not None])}
                  
                  ''')
        

 
    @property
    def total_pnl(self) -> float:
        """Sum of PnL from all completed trades."""
        self._total_pnl = round(sum([trade.pnl for trade in self.completed_trades]), 2)
        return self._total_pnl

    @property
    def win_rate(self) -> float:
        """Win rate using Trade.calculate_win_rate()."""
        self._win_rate = Trade.calculate_win_rate(self.completed_trades)
        return self._win_rate
    
    

if __name__ == '__main__':
    pass
###Outdated test, removed for now