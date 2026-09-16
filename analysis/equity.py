"""Equity simulation over a set of completed trades."""

from pathlib import Path
from typing import Iterable, Optional
import logging
import numpy as np
import pandas as pd

logger = logging.getLogger(__name__)

TRADING_DAYS_PER_YEAR = 252


class EquitySimulator:
    """
    Turns a trades DataFrame into an equity curve, a drawdown series and portfolio metrics.

    Deliberately separate from the backtest: it reads the output of
    BacktestEngine.trades_dataframe() (or a CSV of one), so results from different runs,
    instruments and sessions can be combined, re-weighted and re-simulated without paying for
    another backtest.

    Risk is expressed in R — one R is what a trade risks by definition, so a trade's PnL in R is
    its `r_multiple`. Position size enters twice: `risk_per_trade` scales a strategy's R (giving
    one strategy more weight than another), and `r_value_usd` converts R into money.

    `max_open_risk` caps the risk carried at once, summed across every strategy. A trade that
    would breach the cap is skipped, not deferred: with only entry and exit recorded there is no
    honest price at which to fill it later. Skipped trades are counted so it is visible whether
    the cap actually bites.

    Trades that carry no stop have no R (CONDITION_CLOSE mode) and are dropped with a warning —
    an equity curve in R cannot include them.

    Args:
        trades: DataFrame from trades_dataframe(), or a path to a CSV exported by
            export_trades().
        r_value_usd: Money value of 1R, applied after risk weighting.
        risk_per_trade: R risked per position — a float for every strategy alike, or a dict
            keyed by strategy_name for per-strategy weights. Missing keys default to
            `default_risk`.
        max_open_risk: Maximum total R open at any moment, across all strategies. None for no cap.
        default_risk: Risk used for a strategy absent from a `risk_per_trade` dict.
        starting_equity: Starting balance in USD, for the curve and percentage drawdown.
        strategies: Only simulate these strategy names. None uses all of them.
    """

    def __init__(
        self,
        trades: pd.DataFrame | str | Path,
        r_value_usd: float = 100.0,
        risk_per_trade: float | dict = 1.0,
        max_open_risk: Optional[float] = 3.0,
        default_risk: float = 1.0,
        starting_equity: float = 10_000.0,
        strategies: Optional[Iterable[str]] = None,
    ) -> None:
        self.r_value_usd = r_value_usd
        self.risk_per_trade = risk_per_trade
        self.max_open_risk = max_open_risk
        self.default_risk = default_risk
        self.starting_equity = starting_equity

        # A path is as good as a frame here: re-simulating an exported run is the common case,
        # and it should not require the caller to remember to read the CSV first.
        from_path = isinstance(trades, (str, Path))
        self.source = str(trades) if from_path else ''
        df = pd.read_csv(trades) if from_path else trades.copy()

        missing = {'strategy_name', 'entry_time', 'exit_time', 'r_multiple'} - set(df.columns)
        if missing:
            raise ValueError(f'trades is missing required columns: {sorted(missing)}')

        if strategies is not None:
            df = df[df['strategy_name'].isin(set(strategies))]

        for column in ('entry_time', 'exit_time'):
            if not pd.api.types.is_datetime64_any_dtype(df[column]):
                df[column] = pd.to_datetime(df[column], format='ISO8601', utc=True)

        without_r = df['r_multiple'].isna().sum()
        if without_r:
            logger.warning(f'Dropping {without_r} trades with no R (no stop was set on them).')
            df = df[df['r_multiple'].notna()]

        self.trades = df.sort_values('entry_time').reset_index(drop=True)
        self.skipped_trades = 0
        self._curve: Optional[pd.DataFrame] = None

    def __repr__(self) -> str:
        return (f'EquitySimulator(trades={len(self.trades)}, r_value_usd={self.r_value_usd}, '
                f'max_open_risk={self.max_open_risk})')

    def risk_for(self, strategy_name: str) -> float:
        """R risked on a position from this strategy."""
        if isinstance(self.risk_per_trade, dict):
            return float(self.risk_per_trade.get(strategy_name, self.default_risk))
        return float(self.risk_per_trade)

    def simulate(self) -> pd.DataFrame:
        """
        Walk the trades in entry order, applying the open-risk cap, and build the equity curve.

        Equity is credited when a trade CLOSES, not when it opens, so the curve reflects realised
        results in the order they were actually banked. The cap, by contrast, is checked at entry
        against the risk still open at that moment.

        Returns:
            DataFrame indexed by exit time with one row per accepted trade:
            strategy_name, side, r_multiple, risk_r, pnl_r, pnl_usd, equity, peak, drawdown_usd,
            drawdown_pct, open_risk_at_entry.
        """
        open_positions: list[tuple[pd.Timestamp, float]] = []
        accepted = []
        self.skipped_trades = 0

        for trade in self.trades.itertuples(index=False):
            open_positions = [p for p in open_positions if p[0] > trade.entry_time]
            open_risk = sum(risk for _, risk in open_positions)
            risk = self.risk_for(trade.strategy_name)

            if self.max_open_risk is not None and open_risk + risk > self.max_open_risk + 1e-9:
                self.skipped_trades += 1
                continue

            open_positions.append((trade.exit_time, risk))
            accepted.append({
                'entry_time': trade.entry_time,
                'exit_time': trade.exit_time,
                'strategy_name': trade.strategy_name,
                'side': trade.side,
                'r_multiple': trade.r_multiple,
                'risk_r': risk,
                'pnl_r': trade.r_multiple * risk,
                'open_risk_at_entry': open_risk,
            })

        if self.skipped_trades:
            logger.info(
                f'Open-risk cap of {self.max_open_risk}R skipped {self.skipped_trades} of '
                f'{len(self.trades)} trades ({100 * self.skipped_trades / len(self.trades):.1f}%).'
            )

        if not accepted:
            self._curve = pd.DataFrame()
            return self._curve

        # Realised results are banked in exit order, which is not entry order when trades overlap.
        curve = pd.DataFrame(accepted).sort_values('exit_time').reset_index(drop=True)
        curve['pnl_usd'] = curve['pnl_r'] * self.r_value_usd
        curve['equity'] = self.starting_equity + curve['pnl_usd'].cumsum()
        curve['peak'] = curve['equity'].cummax()
        curve['drawdown_usd'] = curve['equity'] - curve['peak']
        curve['drawdown_pct'] = 100 * curve['drawdown_usd'] / curve['peak']

        self._curve = curve.set_index('exit_time')
        return self._curve

    @property
    def curve(self) -> pd.DataFrame:
        """The equity curve, simulated on first access."""
        if self._curve is None:
            self.simulate()
        return self._curve

    def metrics(self) -> dict:
        """
        Portfolio statistics over the simulated curve.

        Sharpe and the annualised figures are computed on daily returns, so they answer "how did
        this behave as a portfolio", not "how good is the average trade". Expectancy and profit
        factor stay in R, where they are comparable across instruments and position sizes.

        Returns:
            Dict of metrics; empty if nothing was simulated.
        """
        curve = self.curve
        if curve.empty:
            return {}

        pnl_r = curve['pnl_r']
        wins, losses = pnl_r[pnl_r > 0], pnl_r[pnl_r < 0]
        gross_loss = -losses.sum()

        daily_returns = self._daily_returns()
        span_days = max((curve.index.max() - curve.index.min()).days, 1)
        years = span_days / 365.25

        total_pnl = curve['pnl_usd'].sum()
        final_equity = self.starting_equity + total_pnl

        return {
            'trades': len(curve),
            'skipped_by_risk_cap': self.skipped_trades,
            'win_rate_pct': round(100 * len(wins) / len(pnl_r), 2),
            'total_r': round(pnl_r.sum(), 2),
            'expectancy_r': round(pnl_r.mean(), 4),
            'avg_win_r': round(wins.mean(), 3) if len(wins) else 0.0,
            'avg_loss_r': round(losses.mean(), 3) if len(losses) else 0.0,
            'profit_factor': round(wins.sum() / gross_loss, 3) if gross_loss else float('inf'),
            'total_pnl_usd': round(total_pnl, 2),
            'final_equity_usd': round(final_equity, 2),
            'return_pct': round(100 * total_pnl / self.starting_equity, 2),
            'cagr_pct': round(self._cagr(final_equity, years), 2),
            'max_drawdown_usd': round(curve['drawdown_usd'].min(), 2),
            'max_drawdown_pct': round(curve['drawdown_pct'].min(), 2),
            'max_drawdown_r': round((curve['equity'] - curve['peak']).min() / self.r_value_usd, 2),
            'longest_drawdown_days': self.longest_drawdown_days(),
            'sharpe': round(self._sharpe(daily_returns), 3),
            'sortino': round(self._sortino(daily_returns), 3),
            'calmar': round(self._calmar(final_equity, years, curve), 3),
            'max_consecutive_losses': self.max_consecutive_losses(),
            'years': round(years, 2),
        }

    def _daily_returns(self) -> pd.Series:
        """
        Daily returns over every business day in the span, not only the days that traded.

        A day with no trade is a real zero-return day of exposure. Dropping those days shrinks
        the denominator of every risk ratio: on the 11-year CFD set that alone moved Sharpe from
        1.79 to 2.60, so the flat days have to be filled in.
        """
        curve = self.curve
        traded = curve['pnl_usd'].groupby(curve.index.date).sum()
        calendar = pd.date_range(min(traded.index), max(traded.index), freq='B').date
        return traded.reindex(calendar, fill_value=0.0) / self.starting_equity

    def _cagr(self, final_equity: float, years: float) -> float:
        if years <= 0 or final_equity <= 0:
            return 0.0
        return 100 * ((final_equity / self.starting_equity) ** (1 / years) - 1)

    @staticmethod
    def _sharpe(daily_returns: pd.Series) -> float:
        if len(daily_returns) < 2 or daily_returns.std(ddof=1) == 0:
            return 0.0
        return float(daily_returns.mean() / daily_returns.std(ddof=1) * np.sqrt(TRADING_DAYS_PER_YEAR))

    @staticmethod
    def _sortino(daily_returns: pd.Series) -> float:
        """
        Like Sharpe but dividing by downside deviation rather than total volatility.

        Downside deviation is the root mean square of the negative returns taken over the WHOLE
        sample, not the standard deviation among the losing days: the latter measures how alike
        the bad days were and collapses when they are few, which inflates the ratio.
        """
        downside = daily_returns.clip(upper=0.0)
        deviation = float(np.sqrt((downside ** 2).mean()))
        if deviation == 0:
            return 0.0
        return float(daily_returns.mean() / deviation * np.sqrt(TRADING_DAYS_PER_YEAR))

    def _calmar(self, final_equity: float, years: float, curve: pd.DataFrame) -> float:
        """Annual growth per unit of worst drawdown — how dearly the return was bought."""
        worst = abs(curve['drawdown_pct'].min())
        if worst == 0:
            return float('inf')
        return self._cagr(final_equity, years) / worst

    def max_consecutive_losses(self) -> int:
        """Longest run of losing trades, the streak a position size has to survive."""
        run = worst = 0
        for pnl in self.curve['pnl_r']:
            run = run + 1 if pnl < 0 else 0
            worst = max(worst, run)
        return worst

    def longest_drawdown_days(self) -> int:
        """Longest stretch between an equity peak and the recovery of that peak, in days."""
        curve = self.curve
        if curve.empty:
            return 0
        at_peak = curve['equity'] >= curve['peak'] - 1e-9
        last_peak = curve.index[0]
        longest = 0
        for stamp, recovered in at_peak.items():
            if recovered:
                last_peak = stamp
            else:
                longest = max(longest, (stamp - last_peak).days)
        return longest

    def by_strategy(self) -> pd.DataFrame:
        """Per-strategy contribution to the simulated portfolio, sorted by R contributed."""
        curve = self.curve
        if curve.empty:
            return pd.DataFrame()
        grouped = curve.groupby('strategy_name').agg(
            trades=('pnl_r', 'size'),
            total_r=('pnl_r', 'sum'),
            expectancy_r=('pnl_r', 'mean'),
            win_rate_pct=('pnl_r', lambda s: 100 * (s > 0).mean()),
            pnl_usd=('pnl_usd', 'sum'),
        ).round(3)
        return grouped.sort_values('total_r', ascending=False)

    def monthly_returns(self) -> pd.DataFrame:
        """PnL per calendar month in R and USD — the table that shows how lumpy the curve is."""
        curve = self.curve
        if curve.empty:
            return pd.DataFrame()
        months = pd.PeriodIndex(curve.index, freq='M')
        return curve.groupby(months).agg(
            trades=('pnl_r', 'size'), pnl_r=('pnl_r', 'sum'), pnl_usd=('pnl_usd', 'sum'),
        ).round(2)

    def log_run(
        self,
        file_path: str = 'out/backtest_log.csv',
        label: str = '',
        notes: str = '',
        source: str = '',
    ) -> pd.DataFrame:
        """
        Append this simulation to a running log, one row per run.

        The row carries the metrics next to the configuration that produced them — risk weights,
        the open-risk cap, the money value of R, which strategies were included — because a
        metric without its settings is unreadable a week later. Columns are the union across
        appends, so adding a metric later does not break older rows.

        Args:
            file_path: CSV to append to; created with a header if absent.
            label: Short name for this run, e.g. 'cfd 8 strats cap3'.
            notes: Anything worth remembering about the run.
            source: Where the trades came from — set automatically when the simulator was given
                a path.

        Returns:
            The single-row DataFrame that was appended.
        """
        stats = self.metrics()
        if not stats:
            logger.warning('Nothing simulated, so nothing logged.')
            return pd.DataFrame()

        risk = self.risk_per_trade
        row = {
            'run_at': pd.Timestamp.now().isoformat(timespec='seconds'),
            'label': label,
            'trades_source': source or self.source,
            **stats,
            'r_value_usd': self.r_value_usd,
            'starting_equity': self.starting_equity,
            'max_open_risk': self.max_open_risk,
            'risk_per_trade': (f'dict:{risk}' if isinstance(risk, dict) else risk),
            'default_risk': self.default_risk,
            'strategies': ' | '.join(sorted(self.curve['strategy_name'].unique())),
            'first_trade': self.curve.index.min().date().isoformat(),
            'last_trade': self.curve.index.max().date().isoformat(),
            'notes': notes,
        }
        new_row = pd.DataFrame([row])

        destination = Path(file_path)
        destination.parent.mkdir(parents=True, exist_ok=True)
        if destination.exists():
            existing = pd.read_csv(destination)
            combined = pd.concat([existing, new_row], ignore_index=True)
        else:
            combined = new_row
        combined.to_csv(destination, index=False)

        logger.info(f'Logged run to {destination} (now {len(combined)} runs).')
        return new_row

    def log_markdown(
        self,
        file_path: str = 'out/backtest_log.md',
        label: str = '',
        notes: str = '',
    ) -> str:
        """
        Append this run to a human-readable log, newest run last.

        The CSV log is for querying across runs; this one is for reading a single run — the
        headline numbers, then every strategy's contribution, then the yearly PnL, as Markdown
        tables. Both can be written from the same simulation.

        Args:
            file_path: Markdown file to append to; created with a title if absent.
            label: Heading for this run's section.
            notes: Free text placed under the heading.

        Returns:
            The Markdown section that was appended.
        """
        stats = self.metrics()
        if not stats:
            logger.warning('Nothing simulated, so nothing logged.')
            return ''

        risk = self.risk_per_trade
        risk_text = (', '.join(f'{k}={v}' for k, v in risk.items()) if isinstance(risk, dict)
                     else f'{risk}R per trade')

        lines = [
            f"## {label or 'Run'} — {pd.Timestamp.now():%Y-%m-%d %H:%M}",
            '',
        ]
        if notes:
            lines += [f'_{notes}_', '']

        lines += [
            f"**Setup** — 1R = ${self.r_value_usd:,.0f} · start ${self.starting_equity:,.0f} · "
            f"cap {self.max_open_risk}R · risk: {risk_text}",
            f"**Trades** — {self.source or 'in-memory frame'} · "
            f"{self.curve.index.min().date()} to {self.curve.index.max().date()} "
            f"({stats['years']:.1f} years)",
            '',
            '| Metric | Value | Metric | Value |',
            '|---|---|---|---|',
            f"| Trades | {stats['trades']:,} | Final equity | **${stats['final_equity_usd']:,.2f}** |",
            f"| Win rate | {stats['win_rate_pct']:.2f}% | Return | {stats['return_pct']:+.2f}% |",
            f"| Expectancy | {stats['expectancy_r']:+.4f}R | CAGR | **{stats['cagr_pct']:.2f}%** |",
            f"| Total R | {stats['total_r']:+,.2f}R | Max drawdown | **{stats['max_drawdown_pct']:.2f}%** "
            f"(${stats['max_drawdown_usd']:,.0f}) |",
            f"| Avg win | {stats['avg_win_r']:+.3f}R | Max DD in R | {stats['max_drawdown_r']:.1f}R |",
            f"| Avg loss | {stats['avg_loss_r']:.3f}R | Longest DD | {stats['longest_drawdown_days']} days |",
            f"| Profit factor | {stats['profit_factor']:.3f} | Sharpe | {stats['sharpe']:.3f} |",
            f"| Worst losing streak | {stats['max_consecutive_losses']} | Sortino | {stats['sortino']:.3f} |",
            f"| Skipped by cap | {stats['skipped_by_risk_cap']:,} | Calmar | {stats['calmar']:.3f} |",
            '',
            '### Per strategy',
            '',
            '| Strategy | Trades | Total R | Expectancy | Win rate | PnL |',
            '|---|---:|---:|---:|---:|---:|',
        ]

        for name, row in self.by_strategy().iterrows():
            lines.append(
                f"| {name} | {int(row['trades']):,} | {row['total_r']:+,.2f}R | "
                f"{row['expectancy_r']:+.3f}R | {row['win_rate_pct']:.1f}% | "
                f"${row['pnl_usd']:+,.0f} |"
            )

        yearly = self.curve.groupby(self.curve.index.year).agg(
            trades=('pnl_r', 'size'), pnl_r=('pnl_r', 'sum'), pnl_usd=('pnl_usd', 'sum'),
        )
        lines += ['', '### Per year', '', '| Year | Trades | R | PnL |', '|---|---:|---:|---:|']
        for year, row in yearly.iterrows():
            lines.append(f"| {year} | {int(row['trades']):,} | {row['pnl_r']:+.2f}R | "
                         f"${row['pnl_usd']:+,.0f} |")
        lines += ['', '---', '']

        section = '\n'.join(lines)
        destination = Path(file_path)
        destination.parent.mkdir(parents=True, exist_ok=True)
        if not destination.exists():
            destination.write_text('# Backtest log\n\n', encoding='utf-8')
        with destination.open('a', encoding='utf-8') as handle:
            handle.write(section + '\n')

        logger.info(f'Appended run to {destination}.')
        return section

    def report(
        self,
        log_to: Optional[str] = None,
        label: str = '',
        notes: str = '',
        log_md: Optional[str] = None,
    ) -> None:
        """
        Print the metrics, the per-strategy breakdown and yearly PnL.

        Args:
            log_to: Also append this run to that CSV, e.g. 'out/backtest_log.csv'.
            label: Short name for the logged row / Markdown heading.
            notes: Free-text note for the logged row.
            log_md: Also append a readable Markdown section, e.g. 'out/backtest_log.md'.
        """
        stats = self.metrics()
        if not stats:
            print('No trades to simulate.')
            return

        print(f"\n{'=' * 62}")
        print(f'EQUITY SIMULATION  |  1R = ${self.r_value_usd:,.0f}  |  '
              f'start ${self.starting_equity:,.0f}  |  cap {self.max_open_risk}R')
        print('=' * 62)
        print(f"  Trades            {stats['trades']:>12,}   "
              f"(skipped by cap: {stats['skipped_by_risk_cap']})")
        print(f"  Win rate          {stats['win_rate_pct']:>11.2f}%")
        print(f"  Expectancy        {stats['expectancy_r']:>11.4f}R   "
              f"total {stats['total_r']:+,.2f}R")
        print(f"  Avg win / loss    {stats['avg_win_r']:>11.3f}R / {stats['avg_loss_r']:.3f}R")
        print(f"  Profit factor     {stats['profit_factor']:>12.3f}")
        print(f"  Max consec losses {stats['max_consecutive_losses']:>12}")
        print('-' * 62)
        print(f"  Final equity      ${stats['final_equity_usd']:>11,.2f}   "
              f"({stats['return_pct']:+.2f}% over {stats['years']:.1f}y)")
        print(f"  CAGR              {stats['cagr_pct']:>11.2f}%")
        print(f"  Max drawdown      ${stats['max_drawdown_usd']:>11,.2f}   "
              f"({stats['max_drawdown_pct']:.2f}%, {stats['max_drawdown_r']:.1f}R)")
        print(f"  Longest drawdown  {stats['longest_drawdown_days']:>12} days")
        print(f"  Sharpe / Sortino  {stats['sharpe']:>11.3f} / {stats['sortino']:.3f}")
        print(f"  Calmar            {stats['calmar']:>12.3f}")
        print('=' * 62)
        print('\nPer strategy:')
        print(self.by_strategy().to_string())
        print('\nPer year:')
        yearly = self.curve.groupby(self.curve.index.year).agg(
            trades=('pnl_r', 'size'), pnl_r=('pnl_r', 'sum'), pnl_usd=('pnl_usd', 'sum'),
        ).round(2)
        print(yearly.to_string())
        print()

        if log_to:
            self.log_run(log_to, label=label, notes=notes)
        if log_md:
            self.log_markdown(log_md, label=label, notes=notes)
