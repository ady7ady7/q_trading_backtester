"""Economic-event calendar used to include or exclude news days from a backtest."""

from datetime import date, datetime
from typing import Iterable, Optional
import logging
import pandas as pd

logger = logging.getLogger(__name__)


class NewsCalendar:
    """
    Days carrying a scheduled economic event, keyed by exchange-local date.

    Loads a CSV of `date,event,importance` rows — one row per event, so a day with both CPI and
    FOMC appears twice. Dates are exchange-local (the release date as traded, not UTC), which is
    the same key `entry_date` uses in the trades DataFrame, so a filter and a report agree.

    Filtering is per day, not per release window: the file carries no publication times, so a
    news day is blocked in whole. Add a `time` column and this class would need a window-aware
    variant — until then, blocking a whole day is the honest reading.

    Args:
        file_path: CSV with at least `date` and `event` columns.
        events: Only treat these event labels as news, e.g. ('CPI', 'NFP', 'FOMC'). None (the
            default) counts every row in the file — including holidays, if the file lists them.
        importance: Only treat rows of these importance levels as news. None counts all.

    Attributes:
        days: Set of dates carrying at least one matching event.
        events_by_date: Date -> list of event labels on that date.
    """

    def __init__(
        self,
        file_path: str,
        events: Optional[Iterable[str]] = None,
        importance: Optional[Iterable[str]] = None,
    ) -> None:
        self.file_path = file_path
        self.events = set(events) if events is not None else None
        self.importance = set(importance) if importance is not None else None
        self.days: set[date] = set()
        self.events_by_date: dict[date, list[str]] = {}

    def __repr__(self) -> str:
        return f'NewsCalendar(file_path={self.file_path!r}, days={len(self.days)})'

    def load(self) -> bool:
        """
        Read the CSV and build the day index.

        Returns:
            True if loading succeeded, False otherwise. A calendar that fails to load stays
            empty, which blocks nothing — the caller is told via the log rather than silently
            trading through every news day.
        """
        try:
            df = pd.read_csv(self.file_path)

            missing = {'date', 'event'} - set(df.columns)
            if missing:
                logger.error(f'News calendar {self.file_path} is missing columns: {sorted(missing)}')
                return False

            if self.events is not None:
                df = df[df['event'].isin(self.events)]
            if self.importance is not None and 'importance' in df.columns:
                df = df[df['importance'].isin(self.importance)]

            for row in df.itertuples(index=False):
                day = datetime.fromisoformat(str(row.date)).date()
                self.events_by_date.setdefault(day, []).append(row.event)
            self.days = set(self.events_by_date)

            logger.info(
                f'News calendar loaded: {len(self.days)} days from {self.file_path}'
                + (f' (events: {sorted(self.events)})' if self.events else '')
            )
            return True

        except FileNotFoundError:
            logger.error(f'News calendar file not found: {self.file_path}')
            return False
        except Exception as e:
            logger.error(f'Failed to load news calendar: {e}')
            return False

    def is_news_day(self, day: date) -> bool:
        """True if the date carries at least one matching event."""
        return day in self.days

    def events_on(self, day: date) -> list[str]:
        """Event labels on that date, empty if none."""
        return self.events_by_date.get(day, [])
