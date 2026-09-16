"""Monte Carlo resampling of a trade sequence, for judging how much of a result is edge."""

from pathlib import Path
from typing import Literal, Optional
import logging
import numpy as np
import pandas as pd

logger = logging.getLogger(__name__)

METHOD = Literal['shuffle', 'trade_bootstrap', 'day_bootstrap', 'block_bootstrap']


class MonteCarlo:
    """
    Resamples a realised trade sequence to answer four questions a single backtest cannot.

    A backtest gives one path: the one that happened. Resampling asks what other paths the same
    edge could have produced — how deep the drawdown might have gone, how much capital is needed
    to survive it, whether the result is distinguishable from luck, and whether it rests on a
    handful of trades.

    ## Choosing a method

    Every method assumes something about how trades relate to each other, and the right choice
    is the weakest assumption your data supports. Measure first with `independence_report()`.

    | Method | Keeps | Use when |
    |---|---|---|
    | `shuffle` | the exact trade multiset, reordered | trades are independent: one position at a time, one trade a day, no clustering |
    | `trade_bootstrap` | the trade distribution, sampled with replacement | as above, but you also want the sample size to vary — the textbook bootstrap |
    | `day_bootstrap` | whole trading days, sampled with replacement | several trades a day that share a regime, signal or session — the usual case for intraday strategies |
    | `block_bootstrap` | runs of consecutive days | results persist across days: trending regimes, held positions, weekly cycles |

    The failure mode is picking a method that assumes more independence than exists: it breaks up
    clusters of losses and quietly understates drawdown. On the 11-year CFD set, where trades
    inside a day correlate at +0.19, `shuffle` puts the median worst drawdown at -27.5R against a
    realised -34.96R, while `day_bootstrap` lands on -35.0R. Understating risk by a fifth is the
    kind of error that sizes a position too large.

    Going the other way — longer blocks than the dependence justifies — widens the distribution
    and is the conservative error. When in doubt, use the longer block.

    Args:
        trades: An EquitySimulator, a trades DataFrame, or a path to a trades CSV.
        r_value_usd: Money value of 1R, for the USD figures.
        starting_equity: Starting balance, for percentage drawdown and ruin thresholds.
        simulations: Paths to generate.
        seed: Seed, so a run is reproducible.
    """

    def __init__(
        self,
        trades,
        r_value_usd: float = 100.0,
        starting_equity: float = 10_000.0,
        simulations: int = 10_000,
        seed: Optional[int] = 42,
    ) -> None:
        self.r_value_usd = r_value_usd
        self.starting_equity = starting_equity
        self.simulations = simulations
        self.seed = seed
        self.rng = np.random.default_rng(seed)

        curve = self._resolve(trades)
        self.pnl_r = curve['pnl_r'].to_numpy(dtype=float)
        self.days = [group['pnl_r'].to_numpy(dtype=float)
                     for _, group in curve.groupby(curve.index.date)]
        self.curve = curve

    @staticmethod
    def _resolve(trades) -> pd.DataFrame:
        """Accept a simulator, a frame or a path, and return a simulated equity curve."""
        from analysis.equity import EquitySimulator

        if isinstance(trades, EquitySimulator):
            return trades.curve
        if isinstance(trades, (str, Path)) or isinstance(trades, pd.DataFrame):
            return EquitySimulator(trades).curve
        raise TypeError(f'Cannot read trades from {type(trades).__name__}')

    def __repr__(self) -> str:
        return (f'MonteCarlo(trades={len(self.pnl_r)}, days={len(self.days)}, '
                f'simulations={self.simulations:,})')

    # --- measuring the dependence that decides the method ---

    def independence_report(self) -> dict:
        """
        Evidence for which resampling method fits: the more dependence, the longer the block.

        Returns:
            Dict with lag-1 autocorrelation of trade and daily R, trades per day, and a
            recommended method.
        """
        trade_ac = float(pd.Series(self.pnl_r).autocorr(1))
        daily = pd.Series([day.sum() for day in self.days])
        daily_ac = float(daily.autocorr(1)) if len(daily) > 2 else 0.0
        per_day = len(self.pnl_r) / max(len(self.days), 1)

        if abs(daily_ac) > 0.1:
            method = 'block_bootstrap'
            why = 'daily results carry over, so whole days are not independent either'
        elif per_day > 1.5 or abs(trade_ac) > 0.05:
            method = 'day_bootstrap'
            why = 'trades cluster inside a day, so days are the independent unit'
        else:
            method = 'trade_bootstrap'
            why = 'trades look independent, so single trades can be resampled'

        return {
            'trade_autocorr_lag1': round(trade_ac, 4),
            'daily_autocorr_lag1': round(daily_ac, 4),
            'trades_per_day': round(per_day, 2),
            'trading_days': len(self.days),
            'recommended_method': method,
            'reason': why,
        }

    # --- generating paths ---

    def _one_path(self, method: METHOD, block_days: int) -> np.ndarray:
        if method == 'shuffle':
            return self.rng.permutation(self.pnl_r)
        if method == 'trade_bootstrap':
            return self.rng.choice(self.pnl_r, size=len(self.pnl_r), replace=True)
        if method == 'day_bootstrap':
            picks = self.rng.integers(0, len(self.days), len(self.days))
            return np.concatenate([self.days[i] for i in picks])
        if method == 'block_bootstrap':
            blocks = max(1, len(self.days) // block_days)
            starts = self.rng.integers(0, max(1, len(self.days) - block_days + 1), blocks)
            return np.concatenate([day
                                   for start in starts
                                   for day in self.days[start:start + block_days]])
        raise ValueError(f'Unknown method: {method!r}')

    @staticmethod
    def _path_stats(pnl_r: np.ndarray) -> tuple[float, float, float]:
        """Total R, worst drawdown in R, and longest losing streak for one path."""
        equity = np.cumsum(pnl_r)
        drawdown = (equity - np.maximum.accumulate(equity)).min()

        streak = worst = 0
        for value in pnl_r:
            streak = streak + 1 if value < 0 else 0
            worst = max(worst, streak)
        return float(equity[-1]), float(drawdown), worst

    def run(self, method: METHOD = 'day_bootstrap', block_days: int = 5) -> pd.DataFrame:
        """
        Generate the paths and return one row per simulation.

        Args:
            method: See the table in the class docstring.
            block_days: Block length for `block_bootstrap`; ignored otherwise.

        Returns:
            DataFrame with total_r, max_drawdown_r, max_consecutive_losses, final_equity_usd,
            max_drawdown_pct and trades, one row per path.
        """
        self.rng = np.random.default_rng(self.seed)
        rows = []
        for _ in range(self.simulations):
            path = self._one_path(method, block_days)
            total, drawdown, streak = self._path_stats(path)
            rows.append((total, drawdown, streak, len(path)))

        paths = pd.DataFrame(
            rows, columns=['total_r', 'max_drawdown_r', 'max_consecutive_losses', 'trades'])
        paths['final_equity_usd'] = self.starting_equity + paths['total_r'] * self.r_value_usd
        # Percentage drawdown is taken against starting equity: a drawdown deep into a path is
        # measured against a larger balance, but sizing decisions are made from the start.
        paths['max_drawdown_pct'] = (
            100 * paths['max_drawdown_r'] * self.r_value_usd / self.starting_equity)
        return paths

    # --- the four questions ---

    def distribution(self, method: METHOD = 'day_bootstrap', block_days: int = 5) -> dict:
        """
        Percentiles of outcome and drawdown across the resampled paths.

        Answers "how bad could the drawdown have been, and how good the result, on the same
        edge". The realised values are included so it is visible where the actual path sat in
        the distribution.
        """
        paths = self.run(method, block_days)
        actual_total, actual_dd, actual_streak = self._path_stats(self.pnl_r)

        def pct(series, q):
            return round(float(np.percentile(series, q)), 2)

        return {
            'method': method,
            'simulations': self.simulations,
            'actual_total_r': round(actual_total, 2),
            'actual_max_dd_r': round(actual_dd, 2),
            'actual_max_streak': actual_streak,
            'total_r_p5': pct(paths.total_r, 5),
            'total_r_median': pct(paths.total_r, 50),
            'total_r_p95': pct(paths.total_r, 95),
            'max_dd_r_p5': pct(paths.max_drawdown_r, 5),
            'max_dd_r_median': pct(paths.max_drawdown_r, 50),
            'max_dd_r_p95': pct(paths.max_drawdown_r, 95),
            'max_dd_pct_median': pct(paths.max_drawdown_pct, 50),
            'max_dd_pct_p5': pct(paths.max_drawdown_pct, 5),
            'worst_dd_r_seen': round(float(paths.max_drawdown_r.min()), 2),
            'paths_profitable_pct': round(100 * float((paths.total_r > 0).mean()), 2),
            'median_streak': int(paths.max_consecutive_losses.median()),
            'worst_streak_seen': int(paths.max_consecutive_losses.max()),
        }

    def risk_of_ruin(
        self,
        thresholds_pct: tuple = (10, 20, 30, 50),
        method: METHOD = 'day_bootstrap',
        block_days: int = 5,
    ) -> pd.DataFrame:
        """
        Probability of the equity curve falling a given percentage below its starting balance.

        Answers "what R is safe". This is drawdown measured from the *starting* balance, not from
        a running peak, because that is the loss that ends an account: a 30% drawdown from a peak
        reached after doubling is survivable, 30% below where you began may not be.

        Args:
            thresholds_pct: Loss levels to test, as percentages of starting equity.
            method: Resampling method.
            block_days: Block length for `block_bootstrap`.
        """
        self.rng = np.random.default_rng(self.seed)
        worst_below_start = np.empty(self.simulations)
        for i in range(self.simulations):
            equity = np.cumsum(self._one_path(method, block_days)) * self.r_value_usd
            worst_below_start[i] = min(equity.min(), 0.0)

        rows = []
        for level in thresholds_pct:
            loss = -self.starting_equity * level / 100
            rows.append({
                'threshold_pct': level,
                'threshold_usd': round(loss, 2),
                'probability_pct': round(100 * float((worst_below_start <= loss).mean()), 2),
            })
        return pd.DataFrame(rows)

    def significance(self, method: METHOD = 'day_bootstrap', block_days: int = 5) -> dict:
        """
        Whether the realised result stands out against a no-edge null.

        The null is built by keeping the realised R values but flipping each sign at random, which
        holds the win/loss magnitudes and the clustering while forcing expectancy to zero. The
        p-value is the share of null paths reaching at least the realised total.

        A small p-value says the result is unlikely under no edge. It does not say the edge will
        persist: the sample is the same one the parameters were chosen on, so this bounds luck,
        not overfitting.
        """
        self.rng = np.random.default_rng(self.seed)
        actual_total = float(self.pnl_r.sum())

        null_totals = np.empty(self.simulations)
        for i in range(self.simulations):
            path = self._one_path(method, block_days)
            signs = self.rng.choice([-1.0, 1.0], size=len(path))
            null_totals[i] = float((np.abs(path) * signs).sum())

        p_value = float((null_totals >= actual_total).mean())
        return {
            'actual_total_r': round(actual_total, 2),
            'null_median_r': round(float(np.median(null_totals)), 2),
            'null_p95_r': round(float(np.percentile(null_totals, 95)), 2),
            'p_value': round(p_value, 5),
            'significant_at_5pct': p_value < 0.05,
            'note': 'bounds luck on this sample, not overfitting or persistence',
        }

    def drop_best(self, counts: tuple = (1, 5, 10, 20), drop_best_month: bool = True) -> pd.DataFrame:
        """
        What survives when the best trades are removed.

        Answers "does this rest on an edge or on a few shots". No resampling: the realised
        sequence simply loses its largest winners, and the remaining total is reported. A result
        that turns negative after a handful of removals was never a distribution.

        Args:
            counts: How many of the best trades to remove, cumulatively.
            drop_best_month: Also report the total with the single best calendar month removed.
        """
        total = float(self.pnl_r.sum())
        ordered = np.sort(self.pnl_r)[::-1]

        rows = [{'removed': 'nothing', 'trades_left': len(self.pnl_r),
                 'total_r': round(total, 2), 'share_of_original_pct': 100.0}]

        for count in counts:
            if count >= len(ordered):
                continue
            remaining = total - ordered[:count].sum()
            rows.append({
                'removed': f'best {count}',
                'trades_left': len(self.pnl_r) - count,
                'total_r': round(float(remaining), 2),
                'share_of_original_pct': round(100 * remaining / total, 1) if total else 0.0,
            })

        if drop_best_month:
            monthly = self.curve.groupby(pd.PeriodIndex(self.curve.index, freq='M')).pnl_r.sum()
            best_month = monthly.idxmax()
            remaining = total - monthly.max()
            rows.append({
                'removed': f'best month ({best_month})',
                'trades_left': len(self.pnl_r) - int((pd.PeriodIndex(self.curve.index, freq='M') == best_month).sum()),
                'total_r': round(float(remaining), 2),
                'share_of_original_pct': round(100 * remaining / total, 1) if total else 0.0,
            })

        return pd.DataFrame(rows)

    def report(self, method: Optional[METHOD] = None, block_days: int = 5) -> None:
        """
        Print all four analyses, using the method the dependence in the data supports.

        Args:
            method: Force a method. None uses the recommendation from independence_report().
            block_days: Block length when the method is `block_bootstrap`.
        """
        independence = self.independence_report()
        chosen = method or independence['recommended_method']

        print(f"\n{'=' * 66}")
        print(f'MONTE CARLO  |  {len(self.pnl_r):,} trades over {len(self.days):,} days  |  '
              f'{self.simulations:,} paths')
        print('=' * 66)
        print(f"  Trade autocorrelation (lag 1)  {independence['trade_autocorr_lag1']:+.4f}")
        print(f"  Daily autocorrelation (lag 1)  {independence['daily_autocorr_lag1']:+.4f}")
        print(f"  Trades per trading day         {independence['trades_per_day']:.2f}")
        print(f"  Method: {chosen}"
              + ('' if method else f"  (recommended: {independence['reason']})"))

        stats = self.distribution(chosen, block_days)
        print('-' * 66)
        print('  OUTCOME AND DRAWDOWN')
        print(f"    Realised            {stats['actual_total_r']:+8.2f}R   "
              f"worst DD {stats['actual_max_dd_r']:.2f}R   streak {stats['actual_max_streak']}")
        print(f"    Total R    p5/50/95 {stats['total_r_p5']:+8.2f} / {stats['total_r_median']:+.2f} "
              f"/ {stats['total_r_p95']:+.2f}")
        print(f"    Max DD (R) p5/50/95 {stats['max_dd_r_p5']:+8.2f} / {stats['max_dd_r_median']:+.2f} "
              f"/ {stats['max_dd_r_p95']:+.2f}   worst seen {stats['worst_dd_r_seen']:.2f}R")
        print(f"    Max DD (%) median   {stats['max_dd_pct_median']:8.2f}%   "
              f"5th pct {stats['max_dd_pct_p5']:.2f}%")
        print(f"    Profitable paths    {stats['paths_profitable_pct']:8.2f}%")
        print(f"    Losing streak       median {stats['median_streak']}, worst seen "
              f"{stats['worst_streak_seen']}")

        print('-' * 66)
        print(f'  RISK OF RUIN  (1R = ${self.r_value_usd:,.0f} on ${self.starting_equity:,.0f})')
        for row in self.risk_of_ruin(method=chosen, block_days=block_days).itertuples(index=False):
            print(f"    {row.threshold_pct:>3}% below start (${row.threshold_usd:>10,.0f})   "
                  f"{row.probability_pct:>6.2f}%")

        print('-' * 66)
        print('  SIGNIFICANCE vs a no-edge null')
        sig = self.significance(chosen, block_days)
        print(f"    Realised {sig['actual_total_r']:+.2f}R vs null median "
              f"{sig['null_median_r']:+.2f}R (95th {sig['null_p95_r']:+.2f}R)")
        print(f"    p-value {sig['p_value']:.5f}   "
              f"{'significant at 5%' if sig['significant_at_5pct'] else 'NOT significant at 5%'}")
        print(f"    ({sig['note']})")

        print('-' * 66)
        print('  DEPENDENCE ON THE BEST TRADES')
        for row in self.drop_best().itertuples(index=False):
            print(f"    {row.removed:<24} {row.total_r:+9.2f}R   "
                  f"{row.share_of_original_pct:>6.1f}% of original")
        print('=' * 66 + '\n')
