"""Backtest performance metrics and evidence-safe statistical gates.

Daily series are chronological *returns* (not raw PnL mislabeled as returns).
Winner declaration requires adequate sample size, positive OOS evidence, and a
deterministic moving-block bootstrap lower confidence bound on mean daily return
with multiple-testing adjustment (Bonferroni / Holm). Artificial Sharpe
thresholds alone cannot pass the gate.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any, Sequence


# Minimum trading-day samples for robust OOS / holdout inference
DEFAULT_MIN_OOS_DAYS = 30
DEFAULT_MIN_HOLDOUT_DAYS = 30
DEFAULT_MIN_SHARPE_DAYS = 30
# Annualization factor for daily equity returns (NSE trading days ≈ 252)
TRADING_DAYS_PER_YEAR = 252
DEFAULT_BLOCK_SIZE = 5
DEFAULT_N_BOOTSTRAP = 2000
DEFAULT_ALPHA = 0.05
# Final holdout uses a fixed one-sided alpha once (not Bonferroni-shopped across candidates).
# Candidate selection may adjust OOS alpha by n_trials; holdout must not reuse that shopping.
DEFAULT_HOLDOUT_ALPHA = 0.05


@dataclass
class Metrics:
    trades: int
    net_pnl: float
    max_drawdown: float
    profit_factor: float | None
    win_rate: float
    expectancy: float
    sharpe: float | None  # annualized; None when sample inadequate
    daily_returns: list[float] | None = None  # chronological equity returns
    n_daily_returns: int = 0
    mean_daily_return: float | None = None
    sharpe_annualized: float | None = None
    # Uncertainty / inference fields (None when missing evidence)
    bootstrap_mean_lower: float | None = None
    bootstrap_alpha: float | None = None
    bootstrap_n: int | None = None
    inference_reason: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "trades": self.trades,
            "net_pnl": self.net_pnl,
            "max_drawdown": self.max_drawdown,
            "profit_factor": self.profit_factor,
            "win_rate": self.win_rate,
            "expectancy": self.expectancy,
            "sharpe": self.sharpe,
            "sharpe_annualized": self.sharpe_annualized,
            "n_daily_returns": self.n_daily_returns,
            "mean_daily_return": self.mean_daily_return,
            "daily_returns": list(self.daily_returns) if self.daily_returns is not None else None,
            "bootstrap_mean_lower": self.bootstrap_mean_lower,
            "bootstrap_alpha": self.bootstrap_alpha,
            "bootstrap_n": self.bootstrap_n,
            "inference_reason": self.inference_reason,
        }


def chronological_daily_returns(
    daily_pnls: Sequence[float],
    *,
    starting_capital: float,
) -> list[float]:
    """Convert chronological daily PnL into equity returns (not raw PnL)."""
    equity = float(starting_capital)
    rets: list[float] = []
    for dp in daily_pnls:
        prev = equity
        equity += float(dp)
        if prev > 0:
            rets.append(float(dp) / prev)
        elif prev == 0 and float(dp) == 0:
            rets.append(0.0)
        # if prev <= 0 with nonzero pnl, skip ill-defined return
    return rets


def annualized_sharpe(
    daily_returns: Sequence[float],
    *,
    min_days: int = DEFAULT_MIN_SHARPE_DAYS,
) -> float | None:
    """Sample annualized Sharpe from daily returns; None if sample inadequate."""
    n = len(daily_returns)
    if n < min_days:
        return None
    mean = sum(daily_returns) / n
    if n < 2:
        return None
    var = sum((r - mean) ** 2 for r in daily_returns) / (n - 1)
    std = math.sqrt(var)
    if std <= 1e-12:
        return None
    return (mean / std) * math.sqrt(TRADING_DAYS_PER_YEAR)


def _xorshift32(state: int) -> int:
    """Deterministic PRNG step (xorshift32)."""
    x = state & 0xFFFFFFFF
    x ^= (x << 13) & 0xFFFFFFFF
    x ^= (x >> 17) & 0xFFFFFFFF
    x ^= (x << 5) & 0xFFFFFFFF
    return x & 0xFFFFFFFF


def moving_block_bootstrap_mean_lower(
    daily_returns: Sequence[float],
    *,
    alpha: float = DEFAULT_ALPHA,
    block_size: int = DEFAULT_BLOCK_SIZE,
    n_bootstrap: int = DEFAULT_N_BOOTSTRAP,
    seed: int = 0xC0FFEE,
) -> tuple[float | None, str]:
    """One-sided lower confidence bound on mean daily return via moving-block bootstrap.

    Deterministic: same inputs → same bound. Returns (bound, reason).
    Bound is the empirical alpha-quantile of bootstrap means (one-sided lower).
    """
    rets = [float(r) for r in daily_returns]
    n = len(rets)
    if n < 2:
        return None, "bootstrap_insufficient_sample"
    if block_size < 1:
        return None, "bootstrap_invalid_block_size"
    if n_bootstrap < 100:
        return None, "bootstrap_too_few_resamples"
    if not (0.0 < alpha < 0.5):
        return None, "bootstrap_invalid_alpha"

    b = min(block_size, n)
    n_blocks = int(math.ceil(n / b))
    # Circular moving-block: start indices 0..n-1
    means: list[float] = []
    state = seed if seed != 0 else 1
    for _ in range(n_bootstrap):
        sample: list[float] = []
        for _blk in range(n_blocks):
            state = _xorshift32(state)
            start = state % n
            for k in range(b):
                sample.append(rets[(start + k) % n])
                if len(sample) >= n:
                    break
            if len(sample) >= n:
                break
        sample = sample[:n]
        means.append(sum(sample) / n)

    means.sort()
    # One-sided lower (1-alpha) bound: alpha empirical quantile
    idx = int(math.floor(alpha * n_bootstrap))
    idx = max(0, min(idx, n_bootstrap - 1))
    return means[idx], "ok"


def bonferroni_alpha(alpha: float, n_tests: int) -> float:
    """Family-wise alpha under Bonferroni."""
    n = max(1, int(n_tests))
    return float(alpha) / n


def holm_adjusted_pass(
    p_like_scores: Sequence[float],
    *,
    alpha: float = DEFAULT_ALPHA,
) -> list[bool]:
    """Holm step-down: scores are one-sided 'p-like' values in [0,1] (lower = stronger).

    Returns per-hypothesis pass flags in original order.
    """
    m = len(p_like_scores)
    if m == 0:
        return []
    order = sorted(range(m), key=lambda i: p_like_scores[i])
    passed = [False] * m
    for rank, i in enumerate(order):
        threshold = alpha / (m - rank)
        if p_like_scores[i] <= threshold:
            passed[i] = True
        else:
            # step-down: stop
            break
    return passed


def compute_metrics(
    pnls: Sequence[float],
    *,
    starting_capital: float = 200_000.0,
    daily_pnls: Sequence[float] | None = None,
    min_sharpe_days: int = DEFAULT_MIN_SHARPE_DAYS,
    bootstrap_alpha: float | None = None,
    n_bootstrap: int = DEFAULT_N_BOOTSTRAP,
    block_size: int = DEFAULT_BLOCK_SIZE,
    bootstrap_seed: int = 0xC0FFEE,
) -> Metrics:
    trades = len(pnls)
    net = float(sum(pnls))
    wins = [p for p in pnls if p > 0]
    losses = [p for p in pnls if p <= 0]
    win_rate = len(wins) / trades if trades else 0.0
    gross_win = sum(wins)
    gross_loss = abs(sum(losses))
    if gross_loss > 0:
        pf: float | None = gross_win / gross_loss
    elif gross_win > 0:
        pf = None  # infinite PF not representable as evidence; leave None
    else:
        pf = None
    expectancy = net / trades if trades else 0.0

    equity = starting_capital
    peak = equity
    max_dd = 0.0
    for p in pnls:
        equity += p
        peak = max(peak, equity)
        max_dd = max(max_dd, peak - equity)

    daily_rets: list[float] | None = None
    if daily_pnls is not None:
        daily_rets = chronological_daily_returns(daily_pnls, starting_capital=starting_capital)
    else:
        # Trade-level path returns are not daily returns — do not mislabel
        daily_rets = None

    n_daily = len(daily_rets) if daily_rets is not None else 0
    mean_daily = (sum(daily_rets) / n_daily) if daily_rets and n_daily else None
    sharpe = annualized_sharpe(daily_rets, min_days=min_sharpe_days) if daily_rets else None

    boot_lower: float | None = None
    boot_reason: str | None = None
    boot_alpha_used: float | None = None
    if daily_rets is not None and n_daily >= 2 and bootstrap_alpha is not None:
        boot_lower, boot_reason = moving_block_bootstrap_mean_lower(
            daily_rets,
            alpha=bootstrap_alpha,
            block_size=block_size,
            n_bootstrap=n_bootstrap,
            seed=bootstrap_seed,
        )
        boot_alpha_used = bootstrap_alpha
        if boot_reason != "ok":
            boot_lower = None

    return Metrics(
        trades=trades,
        net_pnl=net,
        max_drawdown=max_dd,
        profit_factor=pf,
        win_rate=win_rate,
        expectancy=expectancy,
        sharpe=sharpe,
        daily_returns=list(daily_rets) if daily_rets is not None else None,
        n_daily_returns=n_daily,
        mean_daily_return=mean_daily,
        sharpe_annualized=sharpe,
        bootstrap_mean_lower=boot_lower,
        bootstrap_alpha=boot_alpha_used,
        bootstrap_n=n_bootstrap if boot_lower is not None else None,
        inference_reason=boot_reason,
    )


def sufficient_for_winner(
    train: Metrics,
    test: Metrics,
    *,
    min_trades_train: int = 20,
    min_trades_test: int = 10,
    min_profit_factor: float = 1.1,
    holdout: Metrics | None = None,
    min_trades_holdout: int = 10,
    n_trials: int = 1,
    oos_trading_days: int | None = None,
    holdout_trading_days: int | None = None,
    min_oos_days: int = DEFAULT_MIN_OOS_DAYS,
    min_holdout_days: int = DEFAULT_MIN_HOLDOUT_DAYS,
    alpha: float = DEFAULT_ALPHA,
    holdout_alpha: float = DEFAULT_HOLDOUT_ALPHA,
    oos_fold_positive: bool | None = None,
    require_bootstrap: bool = True,
    # Legacy kwargs accepted but ignored (must not enable arbitrary Sharpe gate)
    multiple_testing_ok: bool | None = None,  # noqa: ARG001 — removed arbitrary path
) -> tuple[bool, str]:
    """Evidence gate for winner declaration.

    Requires:
    - min train/OOS(/holdout) trade samples
    - adequate OOS and holdout *trading-day* samples (default ≥30 each)
    - positive OOS net PnL, profit factor, expectancy quality
    - all chronological OOS folds positive when reported
    - moving-block bootstrap one-sided lower bound on mean OOS daily return > 0
      at Bonferroni-adjusted alpha across the fixed candidate count
    - holdout positive net PnL when provided
    - holdout moving-block bootstrap one-sided lower bound > 0 at fixed
      ``holdout_alpha`` (final test once; not Bonferroni-shopped by n_trials)

    Artificial Sharpe thresholds alone never pass. Missing inference → fail closed.
    """
    if train.trades < min_trades_train:
        return False, f"insufficient_train_trades:{train.trades}<{min_trades_train}"
    if test.trades < min_trades_test:
        return False, f"insufficient_test_trades:{test.trades}<{min_trades_test}"
    if holdout is not None and holdout.trades < min_trades_holdout:
        return False, f"insufficient_holdout_trades:{holdout.trades}<{min_trades_holdout}"

    oos_days = oos_trading_days if oos_trading_days is not None else test.n_daily_returns
    if oos_days < min_oos_days:
        return False, f"insufficient_oos_trading_days:{oos_days}<{min_oos_days}"
    if holdout is not None:
        h_days = holdout_trading_days if holdout_trading_days is not None else holdout.n_daily_returns
        if h_days < min_holdout_days:
            return False, f"insufficient_holdout_trading_days:{h_days}<{min_holdout_days}"

    if test.net_pnl <= 0:
        return False, "test_net_pnl_non_positive"
    if test.profit_factor is None or test.profit_factor < min_profit_factor:
        return False, "test_profit_factor_below_threshold"
    if test.max_drawdown > abs(test.net_pnl) * 3 and test.net_pnl > 0:
        return False, "test_drawdown_excessive_vs_pnl"
    if holdout is not None and holdout.net_pnl <= 0:
        return False, "holdout_net_pnl_non_positive"

    if oos_fold_positive is False:
        return False, "oos_folds_not_all_positive"

    # Robust inference: moving-block bootstrap lower bound on mean daily return
    if require_bootstrap:
        if test.daily_returns is None or test.n_daily_returns < min_oos_days:
            return False, "missing_uncertainty_evidence:oos_daily_returns_unavailable"
        adj_alpha = bonferroni_alpha(alpha, max(1, n_trials))
        # Recompute at adjusted alpha if metrics stored a different alpha
        lower, reason = moving_block_bootstrap_mean_lower(
            test.daily_returns,
            alpha=adj_alpha,
            seed=0xC0FFEE ^ (max(1, n_trials) * 0x9E37),
        )
        if reason != "ok" or lower is None:
            return False, f"missing_uncertainty_evidence:{reason}"
        if lower <= 0:
            return False, f"bootstrap_mean_lower_non_positive:{lower:.6g}@alpha={adj_alpha:.4g}"

        # Final holdout uncertainty: fixed holdout_alpha, not n_trials shopping
        if holdout is not None:
            if holdout.daily_returns is None or holdout.n_daily_returns < min_holdout_days:
                return False, "missing_uncertainty_evidence:holdout_daily_returns_unavailable"
            h_lower, h_reason = moving_block_bootstrap_mean_lower(
                holdout.daily_returns,
                alpha=holdout_alpha,
                seed=0xB00750D ^ 0xA11CE,
            )
            if h_reason != "ok" or h_lower is None:
                return False, f"missing_uncertainty_evidence:holdout_{h_reason}"
            if h_lower <= 0:
                return (
                    False,
                    f"holdout_bootstrap_mean_lower_non_positive:{h_lower:.6g}"
                    f"@alpha={holdout_alpha:.4g}",
                )

    return True, "ok"


def provisional_leader_eligible(
    train: Metrics,
    oos: Metrics,
    *,
    min_trades_train: int = 20,
    min_trades_oos: int = 10,
    min_profit_factor: float = 1.1,
    n_trials: int = 1,
    oos_trading_days: int | None = None,
    min_oos_days: int = DEFAULT_MIN_OOS_DAYS,
    alpha: float = DEFAULT_ALPHA,
    oos_fold_positive: bool = True,
) -> tuple[bool, str]:
    """Development/OOS eligibility for provisional leader selection (no holdout)."""
    return sufficient_for_winner(
        train,
        oos,
        min_trades_train=min_trades_train,
        min_trades_test=min_trades_oos,
        min_profit_factor=min_profit_factor,
        holdout=None,
        n_trials=n_trials,
        oos_trading_days=oos_trading_days,
        min_oos_days=min_oos_days,
        alpha=alpha,
        oos_fold_positive=oos_fold_positive,
        require_bootstrap=True,
    )
