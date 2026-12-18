"""Tick data loader for AlgoBacktest — loads and indexes trade-level tick data."""

from typing import Optional
import pandas as pd
import logging

try:
    from data_paths import resolve as _resolve_data_path
except ImportError:  # uruchomienie spoza katalogu projektu
    import sys as _sys
    from pathlib import Path as _Path
    _sys.path.insert(0, str(_Path(__file__).resolve().parent.parent))
    from data_paths import resolve as _resolve_data_path

logger = logging.getLogger(__name__)


class TickDataLoader:
    """
    Loads raw tick data from CSV and indexes it by date for fast per-day access.

    Args:
        file_path: Path to the raw CSV file.
        timestamp_col: Name of the timestamp column to parse (e.g. 'ts_recv_berlin', 'ts_recv_et').
        timezone: Target timezone for conversion (e.g. 'Europe/Berlin', 'America/New_York').
        chunk_size: Rows per read chunk. Files that do not fit in RAM (multi-GB tick tapes)
            must be loaded this way; None reads the file in one pass.
        start_date: Optional inclusive lower bound (datetime.date) for indexing.
        end_date: Optional inclusive upper bound (datetime.date) for indexing.

    We keep only: datetime (from timestamp_col), price, side.
    Side values: 'B' = aggressive buyer (lifted ask), 'A' = aggressive seller (hit bid), 'N' = ignore.

    Attributes:
        ticks_by_date: dict mapping date -> DataFrame(datetime, price, side), sorted by datetime.
    """

    def __init__(
        self,
        file_path: str,
        timestamp_col: str = 'ts_recv_berlin',
        timezone: str = 'Europe/Berlin',
        chunk_size: Optional[int] = None,
        start_date: Optional[object] = None,
        end_date: Optional[object] = None,
    ) -> None:
        # Duze pliki zyja we wspolnym magazynie poza repo - patrz data_paths.py.
        self.file_path = _resolve_data_path(file_path)
        self.timestamp_col = timestamp_col
        self.timezone = timezone
        self.chunk_size = chunk_size
        self.start_date = start_date
        self.end_date = end_date
        self.ticks_by_date: dict[object, pd.DataFrame] = {}

    def __repr__(self) -> str:
        return f'TickDataLoader(file_path={self.file_path!r}, dates_loaded={len(self.ticks_by_date)})'

    def load_and_index(self) -> bool:
        """
        Load the CSV, parse the timestamp column, and build a per-date index.

        Only keeps rows where side is 'B' or 'A' (drops 'N' and any other values).

        Returns:
            True if loading succeeded, False otherwise.
        """
        try:
            logger.info(f'Loading tick data from {self.file_path}...')
            df = pd.read_csv(
                self.file_path,
                usecols=[self.timestamp_col, 'price', 'side'],
                dtype={'price': float, 'side': str},
            )

            df['datetime'] = pd.to_datetime(df[self.timestamp_col], utc=True).dt.tz_convert(self.timezone)
            df = df.drop(columns=[self.timestamp_col])

            df = df[df['side'].isin(['B', 'A'])].copy()

            df['date'] = df['datetime'].dt.date
            df = df[['date', 'datetime', 'price', 'side']].sort_values('datetime')

            for date, group in df.groupby('date'):
                self.ticks_by_date[date] = group[['datetime', 'price', 'side']].reset_index(drop=True)

            logger.info(f'Tick data indexed: {len(self.ticks_by_date)} trading days loaded.')
            return True

        except FileNotFoundError:
            logger.error(f'Tick data file not found: {self.file_path}')
            return False
        except Exception as e:
            logger.error(f'Failed to load tick data: {e}')
            return False

    def _prepare_chunk(self, df: pd.DataFrame) -> pd.DataFrame:
        """Parse timestamps, drop non-aggressive ticks, and restrict to the configured date range."""
        df['datetime'] = pd.to_datetime(df[self.timestamp_col], utc=True).dt.tz_convert(self.timezone)
        df = df.drop(columns=[self.timestamp_col])
        df = df[df['side'].isin(['B', 'A'])].copy()
        df['date'] = df['datetime'].dt.date

        if self.start_date is not None:
            df = df[df['date'] >= self.start_date]
        if self.end_date is not None:
            df = df[df['date'] <= self.end_date]

        return df[['date', 'datetime', 'price', 'side']]

    def load_and_index_chunked(self) -> bool:
        """
        Load the CSV in chunks and build a per-date index, for tapes too large to fit in RAM.

        Days are accumulated across chunks, so a day split over a chunk boundary stays whole.
        Set chunk_size, and optionally start_date/end_date, on the instance.

        Returns:
            True if loading succeeded, False otherwise.
        """
        chunk_size = self.chunk_size or 5_000_000
        try:
            logger.info(f'Loading tick data from {self.file_path} in chunks of {chunk_size:,} rows...')
            partials: dict[object, list[pd.DataFrame]] = {}
            rows_kept = 0

            reader = pd.read_csv(
                self.file_path,
                usecols=[self.timestamp_col, 'price', 'side'],
                dtype={'price': float, 'side': str},
                chunksize=chunk_size,
            )
            for i, chunk in enumerate(reader, start=1):
                prepared = self._prepare_chunk(chunk)
                rows_kept += len(prepared)
                for date, group in prepared.groupby('date'):
                    partials.setdefault(date, []).append(group[['datetime', 'price', 'side']])
                logger.debug(f'Chunk {i} processed | kept {rows_kept:,} rows | {len(partials)} dates so far')

            for date, frames in partials.items():
                day = pd.concat(frames, ignore_index=True) if len(frames) > 1 else frames[0]
                self.ticks_by_date[date] = day.sort_values('datetime').reset_index(drop=True)

            logger.info(f'Tick data indexed: {len(self.ticks_by_date)} trading days, {rows_kept:,} ticks.')
            return True

        except FileNotFoundError:
            logger.error(f'Tick data file not found: {self.file_path}')
            return False
        except Exception as e:
            logger.error(f'Failed to load tick data: {e}')
            return False

    def get_ticks_for_day(self, date: object) -> Optional[pd.DataFrame]:
        """
        Return the tick DataFrame for a given date, or None if not available.

        Args:
            date: datetime.date object.

        Returns:
            DataFrame with columns [datetime, price, side] sorted ascending, or None.
        """
        return self.ticks_by_date.get(date)

    def get_session_ticks(self, date: object, start, end) -> Optional[pd.DataFrame]:
        """
        Return ticks for a given date filtered to a session time window.

        Args:
            date: datetime.date object.
            start: datetime.time — session start (inclusive).
            end: datetime.time — session end (inclusive).

        Returns:
            Filtered DataFrame with columns [datetime, price, side], or None if empty.
        """
        day_ticks = self.get_ticks_for_day(date)
        if day_ticks is None:
            return None
        tick_time = day_ticks['datetime'].dt.time
        mask = (tick_time >= start) & (tick_time <= end)
        result = day_ticks[mask].reset_index(drop=True)
        return result if not result.empty else None
