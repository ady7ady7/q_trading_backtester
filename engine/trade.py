"""Trade management for completed positions."""
from typing import Optional

class Trade:
    '''
    Represents a completed trade
    
    Attributes:
        ticker: Trading symbol.
        side: 'BUY' or 'SELL'.
        entry_price: Entry price.
        exit_price: Exit price.
        quantity: Number of units.
        entry_time: Entry timestamp (string or datetime).
        exit_time: Exit timestamp (string or datetime).
        pnl: Profit/Loss (calculated automatically).
        exit_reason: 'SL', 'TP', or 'MANUAL'.
    '''
    
    def __init__(self,
                 position_id: str,
                 ticker: str,
                 side: str,
                 entry_price: float,
                 exit_price: float,
                 quantity: float,
                 entry_time: Optional[str] = None,
                 exit_time: Optional[str] = None,
                 stop_loss: Optional[float] = None,
                 take_profit: Optional[float] = None,
                 exit_reason: Optional[str] = None,
                 strategy_id: Optional[str] = None,
                 strategy_name: Optional[str] = None,
                 ):
        
        """Initialize a completed trade and calculate P&L."""
        
        self._position_id = position_id
        self._ticker = ticker
        self._side = side.upper()
        self._entry_price = entry_price
        self._exit_price = exit_price
        self._quantity = quantity
        self._entry_time = entry_time
        self._exit_time = exit_time
        self._stop_loss = stop_loss
        self._take_profit = take_profit
        self.strategy_id = strategy_id
        self.strategy_name = strategy_name
        
        if exit_reason is not None:
            self._exit_reason = exit_reason.lower()
        else:
            self._exit_reason = ''

        # True only when a bar-resolved exit came from a bar spanning both the stop and the target,
    # so the result rests on an assumption. Tick-resolved trades are decided by chronology and
    # leave it False.
        self.was_conflicted: bool = False

    #Properties - is_winner + pnl + return_percent
        self.__r_multiple: Optional[float] = None
        self.__pnl: Optional[float] = None
        self.__is_winner: Optional[bool] = None
        self.__return_percent: Optional[float] = None
        self.__risk_reward_ratio: Optional[float] = None
        
    def __str__(self):
        """
        User-friendly representation.

        Format: [WIN/LOSS] SIDE QUANTITY TICKER: ENTRY -> EXIT (REASON) | P&L: $X.XX
        Example: [WIN] BUY 10000 EURUSD: 1.0800 -> 1.0850 (TP) | P&L: $500.00
        """
        
        if self.is_winner == True:
            result = '[WIN]'
        else:
            result = '[LOSS]'
        
        strategy_tag = f'[@{self.strategy_name} | {self.strategy_id}] ' if self.strategy_name else ''
        return (f'{strategy_tag} | Entry time: {self._entry_time}, Exit time: {self._exit_time} | Trade {self._position_id}: {result} {self._side} {self._quantity} {self._ticker}: '
                f'{self._entry_price} -> {self._exit_price} ({self._exit_reason}) | P&L: ${self.pnl:.2f}, SL: {self._stop_loss}, TP: {self._take_profit}, R: {self.r_multiple}, R:R Ratio: {self.risk_reward_ratio}')
    
    def __repr__(self):
        
        
        return (f'Trade(position_id={self._position_id!r}, | Entry time: {self._entry_time!r}, Exit time: {self._exit_time!r} | ticker={self._ticker!r}, side={self._side!r}, '
                f'entry_price={self._entry_price}, exit_price={self._exit_price}, '
                f'quantity={self._quantity}, pnl={self.pnl:.2f}, exit_reason={self._exit_reason!r}, '
                f'strategy_id={self.strategy_id!r}, strategy_name={self.strategy_name!r})'
        )
    
    @property
    def position_id(self) -> str:
        '''Read-only property of position id - generated in Position'''
        return self._position_id

    # --- Read-only views of the trade as it was recorded ---
    # A closed trade is a historical fact, so these expose the stored values without allowing
    # them to be rewritten. Reporting, DataFrame export and analysis read through these rather
    # than reaching for the underscore attributes.

    @property
    def ticker(self) -> str:
        '''Instrument the trade was taken on.'''
        return self._ticker

    @property
    def side(self) -> str:
        '''BUY or SELL, normalised to upper case at construction.'''
        return self._side

    @property
    def entry_price(self) -> float:
        '''Price the position was opened at.'''
        return self._entry_price

    @property
    def exit_price(self) -> float:
        '''Price the position was closed at.'''
        return self._exit_price

    @property
    def quantity(self) -> float:
        '''Units traded.'''
        return self._quantity

    @property
    def entry_time(self) -> Optional[str]:
        '''Timestamp of the entry, as recorded (ISO string) or None.'''
        return self._entry_time

    @property
    def exit_time(self) -> Optional[str]:
        '''Timestamp of the exit, as recorded (ISO string) or None.'''
        return self._exit_time

    @property
    def stop_loss(self) -> Optional[float]:
        '''Stop level the position carried, or None if it had no stop.'''
        return self._stop_loss

    @property
    def take_profit(self) -> Optional[float]:
        '''Target level the position carried, or None if it had no target.'''
        return self._take_profit

    @property
    def exit_reason(self) -> str:
        '''Lower-case reason the position closed, e.g. 'buy tp hit'. Empty string if unset.'''
        return self._exit_reason

    @property
    def risk_points(self) -> Optional[float]:
        '''
        Distance from entry to stop, in instrument points — the 1R the trade was risking.

        Returns None when no stop was set (CONDITION_CLOSE mode), which is also when
        r_multiple is None.
        '''
        if self._stop_loss is None:
            return None
        return abs(self._entry_price - self._stop_loss)

    def to_dict(self) -> dict:
        '''
        Flatten the trade into one record: what was recorded plus what is derived from it.

        This is the single definition of a trade row — DataFrame export, CSV and any future
        JSON serialisation all go through it, so they cannot drift apart.
        '''
        return {
            'position_id': self._position_id,
            'strategy_id': self.strategy_id,
            'strategy_name': self.strategy_name,
            'ticker': self._ticker,
            'side': self._side,
            'entry_time': self._entry_time,
            'exit_time': self._exit_time,
            'entry_price': self._entry_price,
            'exit_price': self._exit_price,
            'quantity': self._quantity,
            'stop_loss': self._stop_loss,
            'take_profit': self._take_profit,
            'risk_points': self.risk_points,
            'pnl': self.pnl,
            'r_multiple': self.r_multiple,
            'return_percent': self.return_percent,
            'risk_reward_ratio': self.risk_reward_ratio,
            'exit_reason': self._exit_reason,
            'is_winner': self.is_winner,
            'was_conflicted': self.was_conflicted,
        }


    @property
    def pnl(self) -> float:
        '''
        Calculate profit/loss based on side.

        Returns:
            P&L in currency units.
        '''
        if self._side != 'BUY' and self._side != 'SELL':
            print('Incorrect side, it should be either BUY or SELL (case insensitive)')
            return None
        elif self._exit_price < 0 or self._entry_price < 0:
            print('Incorrect exit price or entry price, it should be above 0!')
            return None
        
        if self._side == 'BUY':
            self.__pnl = (self._exit_price - self._entry_price) * self._quantity
            return self.__pnl
        elif self._side == 'SELL':
            self.__pnl = (self._entry_price - self._exit_price) * self._quantity
            return self.__pnl
        
    @property
    def r_multiple(self) -> float:
        '''Calculates the R multiple based on pnl, entry price and stop loss times quantity (risked value)'''
        if self._stop_loss is None or self._stop_loss == self._entry_price:
            return None
        else:
            self.__r_multiple = round(self.pnl / (abs(self._entry_price - self._stop_loss) * self._quantity), 2)
            return self.__r_multiple
        
    @property 
    def is_winner(self) -> bool:
        '''A property created to check if trade was profitable.'''
        if self.pnl > 0:
            self.__is_winner = True
        else:
            self.__is_winner = False
            
        return self.__is_winner
    
    @property
    def return_percent(self) -> float:
        '''A property used to calculate the %P/L'''
        if self._side == 'BUY':
            self.__return_percent = ((self._exit_price - self._entry_price) / self._entry_price) * 100
        else:
            self.__return_percent = ((self._entry_price - self._exit_price) / self._entry_price) * 100
            
        return self.__return_percent
    
    @property
    def risk_reward_ratio(self) -> Optional[float]:
        '''A property used to calc R:R ratio. Returns None if SL or TP not set.'''
        if self._stop_loss is None or self._take_profit is None:
            return None
        if self._stop_loss == self._entry_price:
            return 0
        self.__risk_reward_ratio = abs(self._take_profit - self._entry_price) / abs(self._entry_price - self._stop_loss)
        return self.__risk_reward_ratio
    
    @classmethod
    def calculate_win_rate(cls, trades: list['Trade']) -> float:
        """
        Calculate win rate from list of trades.

        Args:
            trades: List of Trade objects.

        Returns:
            Win rate as percentage (0-100).
            Returns 0 if no trades.
        """

        if not trades:
            return 0.0
        trades_profits = [trade.pnl for trade in trades]
        winners = [profit for profit in trades_profits if profit > 0]
        return (len(winners) / len(trades_profits)) * 100