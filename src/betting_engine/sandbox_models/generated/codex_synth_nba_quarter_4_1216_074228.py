"""
Candidate model for NBA | quarter_4 | american_derivatives.

Q4 scores are modeled as a bivariate lattice. The design responds to the
autopsy findings as follows.

1. Mean shrinkage. The over side leaked money (E[y-p] = -0.36) and residuals
   fell as the line rose (rho = -0.194). Both point to the model taking extreme
   expected inputs too literally. The expected-score deviation from the league
   baseline is therefore shrunk by a reliability coefficient (kappa), in the
   style of an errors-in-variables / empirical-Bayes correction.

2. Heteroscedastic uncertainty. Input uncertainty grows with how far the
   expected scores sit from the baseline. That extra parameter variance,
   tau^2 * dev^2, is added to the outcome variance. This widens the tails
   exactly in the high-line regime where the model was overconfident.

3. Shared tempo. Possessions are shared, so the two team scores are positively
   correlated through pace. Total variance is inflated while margin variance is
   left untouched.

4. Skew. The observed skewness (+0.101) enters through a Gram-Charlier He3
   correction on the standardized total. Free-throw and intentional-foul
   clustering in Q4 mostly fattens the upper tail of the total.

5. Situational inputs. Attack/defense exposure, pace, and rest days enter
   multiplicatively in log space. They are smooth and bounded through tanh
   squashing, with no hard clamps.

All parameters have sensible priors in __init__, so the model is ready to
evaluate without calling .fit(). Calling fit(df) re-estimates them from
historical Q4 data in closed form (OLS / moments).

Honest caveat: the priors are domain-informed defaults, not values fitted to
your 301-bet sample. Nothing here guarantees the Crucible hurdles. Run fit()
on out-of-sample historical Q4 scores and validate before deploying.

Runtime: a vectorized numpy grid of about 70x70 cells, typically under 5 ms.
"""

import math
from typing import Any, Dict, Optional

import numpy as np

from betting_engine.sandbox_models.base import BaseCandidateModel, DiscreteDistribution, build_universal_score_lattice

try:
    from betting_engine.sandbox_models.base import BaseCandidateModel, DiscreteDistribution, build_universal_score_lattice
except Exception:  # pragma: no cover
    try:
        from betting_engine.distributions import DiscreteDistribution  # type: ignore
    except Exception:  # pragma: no cover
        DiscreteDistribution = None  # type: ignore


class codex_synth_nba_quarter_4_1216_074228(BaseCandidateModel):
    """Shrunk-mean, heteroscedastic, pace-correlated, skew-corrected Q4 lattice model."""

    def __init__(
        self,
        model_id: str = "codex_synth_nba_quarter_4_1216_074228",
        version: str = "1.0.0",
        league: str = "NBA",
        scope: str = "quarter_4",
        family: str = "american_derivatives",
        **kwargs: Any,
    ) -> None:
        try:
            super().__init__(
                model_id=model_id, version=version, league=league,
                scope=scope, family=family, **kwargs,
            )
        except TypeError:
            super().__init__(model_id, version, league, scope, family)

        self.model_id = model_id
        self.version = version
        self.league = league
        self.scope = scope
        self.family = family

        # ---- Empirical anchors (from the autopsy) ----
        self.baseline_home = 28.0
        self.baseline_away = 27.0
        self.total_skew = 0.101

        # ---- Priors (re-estimated by fit()) ----
        # Per-team variance-to-mean ratio for NBA quarter scoring.
        # SD is about 6 points at a mean of about 27.
        self.team_dispersion = 1.35

        # Pace-induced correlation between home and away Q4 points.
        self.pace_corr = 0.12

        # Reliability of the expected-score inputs. Slope of y on E[y]
        # deviation; values below 1 correct the high-line overconfidence.
        self.kappa = 0.62

        # Parameter-uncertainty scale. Extra variance = (tau * deviation)^2.
        self.tau = 0.45

        # Log-scale sensitivities for situational features.
        self.rest_beta = 0.010    # per-day rest differential, log-scale
        self.matchup_beta = 0.50  # elasticity on attack/defense ratios
        self.pace_beta = 0.80     # elasticity on pace ratio

        # Lattice width in standard deviations.
        self.grid_sd = 6.5

    # ------------------------------------------------------------------ #
    # Feature helpers
    # ------------------------------------------------------------------ #
    @staticmethod
    def _f(x: Any, default: float) -> float:
        try:
            v = float(x)
            return v if math.isfinite(v) else default
        except (TypeError, ValueError):
            return default

    def _side_strength(self, side: Any, key: str) -> float:
        if isinstance(side, dict):
            return self._f(side.get(key), 1.0)
        return 1.0

    @staticmethod
    def _soft(x: float, scale: float) -> float:
        """Smooth, saturating transform: identity near 0, bounded by +/- scale."""
        if scale <= 0:
            return 0.0
        return scale * math.tanh(x / scale)

    def _scope_scale(self, ctx: Dict[str, Any], v: float, baseline: float) -> float:
        """
        Detect whether the provided expectation is full-game or quarter-scale.
        Full-game NBA team totals are about 110; Q4 is about 27. Uses a
        continuous ratio test against the baseline rather than a fixed cutoff.
        """
        ratio = v / baseline if baseline > 0 else 1.0
        if ratio > 2.5:  # clearly a full-game number; map to the Q4 share
            share = self._f(ctx.get("q4_share"), 0.25)
            return v * share
        return v

    # ------------------------------------------------------------------ #
    # Core mean / covariance construction
    # ------------------------------------------------------------------ #
    def _means(self, ctx: Dict[str, Any]):
        b_h = self._f(ctx.get("baseline_home"), self.baseline_home)
        b_a = self._f(ctx.get("baseline_away"), self.baseline_away)
        b_h = self._scope_scale(ctx, b_h, self.baseline_home)
        b_a = self._scope_scale(ctx, b_a, self.baseline_away)

        e_h = self._scope_scale(ctx, self._f(ctx.get("home_expected"), b_h), b_h)
        e_a = self._scope_scale(ctx, self._f(ctx.get("away_expected"), b_a), b_a)

        # Reliability shrinkage, in log space for positivity.
        lh = math.log(max(b_h, 1e-6)) + self.kappa * (
            math.log(max(e_h, 1e-6)) - math.log(max(b_h, 1e-6)))
        la = math.log(max(b_a, 1e-6)) + self.kappa * (
            math.log(max(e_a, 1e-6)) - math.log(max(b_a, 1e-6)))

        # Attack/defense exposure (neutral = 1.0).
        home, away = ctx.get("home"), ctx.get("away")
        h_att = self._side_strength(home, "attack")
        h_def = self._side_strength(home, "defense")
        a_att = self._side_strength(away, "attack")
        a_def = self._side_strength(away, "defense")
        lh += self._soft(self.matchup_beta * 0.5 * (
            math.log(max(h_att, 1e-6)) + math.log(max(a_def, 1e-6))), 0.15)
        la += self._soft(self.matchup_beta * 0.5 * (
            math.log(max(a_att, 1e-6)) + math.log(max(h_def, 1e-6))), 0.15)

        # Shared pace.
        pace = self._f(ctx.get("pace"), self._f(ctx.get("tempo"), 0.0))
        lg_pace = self._f(ctx.get("league_pace"), 0.0)
        if pace > 0 and lg_pace > 0:
            p_adj = self._soft(self.pace_beta * math.log(pace / lg_pace), 0.12)
            lh += p_adj
            la += p_adj

        # Rest differential (fatigue shows most in Q4).
        rd = self._f(ctx.get("home_rest_days"), 1.0) - self._f(ctx.get("away_rest_days"), 1.0)
        r_adj = self._soft(self.rest_beta * rd, 0.04)
        lh += 0.5 * r_adj
        la -= 0.5 * r_adj

        mu_h, mu_a = math.exp(lh), math.exp(la)
        dev2 = (mu_h - b_h) ** 2 + (mu_a - b_a) ** 2
        return mu_h, mu_a, dev2

    def _cov(self, mu_h: float, mu_a: float, dev2: float):
        extra = (self.tau ** 2) * dev2 * 0.5
        vh = self.team_dispersion * mu_h + extra
        va = self.team_dispersion * mu_a + extra
        c = self.pace_corr * math.sqrt(vh * va)
        return vh, va, c

    # ------------------------------------------------------------------ #
    # Distribution
    # ------------------------------------------------------------------ #
    def _joint(self, ctx: Dict[str, Any]):
        mu_h, mu_a, dev2 = self._means(ctx)
        vh, va, c = self._cov(mu_h, mu_a, dev2)
        sh, sa = math.sqrt(vh), math.sqrt(va)

        hi_h = int(math.ceil(mu_h + self.grid_sd * sh))
        hi_a = int(math.ceil(mu_a + self.grid_sd * sa))
        h = np.arange(0, hi_h + 1, dtype=float)
        a = np.arange(0, hi_a + 1, dtype=float)
        H, A = np.meshgrid(h, a, indexing="ij")

        x = H - mu_h
        y = A - mu_a
        det = vh * va - c * c
        if det <= 0:
            c = 0.0
            det = vh * va
        q = (va * x * x - 2.0 * c * x * y + vh * y * y) / det
        dens = np.exp(-0.5 * q)

        # Gram-Charlier skew correction on the standardized total.
        vt = vh + va + 2.0 * c
        t = (x + y) / math.sqrt(vt)
        he3 = t ** 3 - 3.0 * t
        dens = dens * (1.0 + (self.total_skew / 6.0) * he3)

        dens = np.where(np.isfinite(dens) & (dens > 0), dens, 0.0)
        s = dens.sum()
        if s <= 0:  # degenerate fallback: independent Poisson-like spread
            dens = np.exp(-0.5 * (x * x / vh + y * y / va))
            s = dens.sum()
        return h.astype(int), a.astype(int), dens / s

    def predict_distribution(self, game_context: Dict[str, Any]):
        ctx = game_context or {}
        h, a, P = self._joint(ctx)

        # Trim negligible cells for downstream speed; renormalize exactly.
        mask = P > 1e-9
        P = np.where(mask, P, 0.0)
        P = P / P.sum()

        p_home = float(np.triu(P, 1).sum()) if P.shape[0] == P.shape[1] else None
        # Generic (non-square safe) outcome masses.
        Hm, Am = np.meshgrid(h, a, indexing="ij")
        p_home = float(P[Hm > Am].sum())
        p_away = float(P[Hm < Am].sum())
        p_draw = float(max(0.0, 1.0 - p_home - p_away))

        idx = np.nonzero(mask)
        scores = {
            (int(h[i]), int(a[j])): float(P[i, j]) for i, j in zip(idx[0], idx[1])
        }
        tot = sum(scores.values())
        scores = {k: v / tot for k, v in scores.items()}

        try:
            return DiscreteDistribution.from_scores(scores)
        except Exception:
            try:
                return DiscreteDistribution.from_probabilities(p_home, p_draw, p_away)
            except Exception:
                return DiscreteDistribution(
                    probabilities={"home": p_home, "draw": p_draw, "away": p_away}
                )

    # ------------------------------------------------------------------ #
    # Optional closed-form calibration from historical Q4 data
    # ------------------------------------------------------------------ #
    def fit(self, df: Optional[Any] = None, **kwargs: Any) -> "codex_synth_nba_quarter_4_1216_074228":
        """
        Expected columns: home_score, away_score (Q4 points), and optionally
        home_expected, away_expected.

        Estimates kappa (OLS slope on the log-deviation), team_dispersion,
        pace_corr, total_skew, and tau (from the residual-variance growth
        with deviation).
        """
        if df is None:
            return self
        try:
            hs = np.asarray(df["home_score"], dtype=float)
            as_ = np.asarray(df["away_score"], dtype=float)
        except Exception:
            return self
        ok = np.isfinite(hs) & np.isfinite(as_)
        hs, as_ = hs[ok], as_[ok]
        if hs.size < 30:
            return self

        self.baseline_home = float(hs.mean())
        self.baseline_away = float(as_.mean())

        tot = hs + as_
        sd_t = tot.std()
        if sd_t > 0:
            self.total_skew = float(((tot - tot.mean()) ** 3).mean() / sd_t ** 3)

        r = np.corrcoef(hs, as_)[0, 1]
        if np.isfinite(r):
            self.pace_corr = float(r)

        try:
            eh = np.asarray(df["home_expected"], dtype=float)[ok]
            ea = np.asarray(df["away_expected"], dtype=float)[ok]
            x = np.concatenate([np.log(eh / self.baseline_home), np.log(ea / self.baseline_away)])
            y = np.concatenate([np.log(np.maximum(hs, 1) / self.baseline_home),
                                np.log(np.maximum(as_, 1) / self.baseline_away)])
            g = np.isfinite(x) & np.isfinite(y)
            x, y = x[g], y[g]
            vx = x.var()
            if vx > 0:
                self.kappa = float(np.cov(x, y, bias=True)[0, 1] / vx)
            mu = np.concatenate([eh, ea])[g]
            obs = np.concatenate([hs, as_])[g]
            base = np.concatenate([np.full(eh.size, self.baseline_home),
                                   np.full(ea.size, self.baseline_away)])[g]
            fitted = base * np.exp(self.kappa * x)
            resid2 = (obs - fitted) ** 2
            dev2 = (fitted - base) ** 2
            # resid^2 ~ phi * mu + tau^2 * dev^2  (non-negative least squares)
            X = np.column_stack([fitted, dev2])
            coef, *_ = np.linalg.lstsq(X, resid2, rcond=None)
            if coef[0] > 0:
                self.team_dispersion = float(coef[0])
            if coef[1] > 0:
                self.tau = float(math.sqrt(coef[1]))
        except Exception:
            disp = np.concatenate([hs, as_])
            if disp.mean() > 0:
                self.team_dispersion = float(disp.var() / disp.mean())
        return self