
'''Abstract Method Class - base strategy'''

from abc import ABC, abstractmethod
from datetime import time
import pandas as pd
import uuid
    

class BaseStrategy(ABC):
    '''A class with abstract method used to generate trading signal'''
    def __init__(self, name: str, news_calendar=None, trade_news_days: bool = False):
        '''
        Args:
            name: Human-readable label shown in reports.
            news_calendar: Optional NewsCalendar. Without one, every day is tradable.
            trade_news_days: False (default) stands aside on days the calendar lists; True trades
                them anyway, so a strategy built for news days can be tested on the same engine.
                Running the same strategy both ways is how the effect of the filter is measured.
        '''
        self.name = name
        self.strategy_id = str(uuid.uuid4())
        self.news_calendar = news_calendar
        self.trade_news_days = trade_news_days

    def day_is_tradable(self, current_date) -> bool:
        '''Whether the news filter allows trading on this date. No calendar means no filter.'''
        if self.news_calendar is None or self.trade_news_days:
            return True
        return not self.news_calendar.is_news_day(current_date)
        
    @abstractmethod
    def generate_signal(self, row: pd.Series, current_date) -> str:
        pass
    
    def session_start(self) -> time:
        return None

    def session_end(self) -> time:
        return None
    
    def get_sl(self, row: pd.Series, current_date) -> float:
        '''Override to give dynamic SL. This is just default.'''
        return row['open'] - 50


    def get_tp(self, row: pd.Series, current_date) -> float:
        '''Override to provide dynamic TP. This is just default.'''
        return row['open'] + 50
        

    def get_name(self) -> str:
        '''inherited method to fetch a given strategy name'''
        return self.name
    
    def prepare(self, df: pd.DataFrame) -> None:
        '''Optionally pre-calculate daily values for relevant levels for a given strategy. Default is None'''
        pass