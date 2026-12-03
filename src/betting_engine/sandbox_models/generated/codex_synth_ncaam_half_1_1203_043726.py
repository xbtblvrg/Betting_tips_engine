"""
Candidate model for NCAAM | half_1 | home_total.

Structure:
  1. Situational mean: the home first-half points projection, built
     multiplicatively from attack/defense exposure, tempo, and rest, then
     shrunk toward the empirical domain anchor.
  2. Precision-weighted fusion: the model mean is combined with the contract
     line, treated as a noisy observation of the true mean rather than as a
     vig-bearing probability. This targets the tail-hubris pathology
     (rho(p_mod - p_mkt, y - p) = -0.425).
  3. Predictive variance: intrinsic scoring variance plus mean-estimation
     uncertainty. This targets the overconfidence pathology (E[y - p] < 0).
  4. Right skew: a shifted gamma with its first three moments matched to
     the mean, the variance, and the observed skewness (+0.212), discretised
     exactly via CDF differences on the integer lattice.
  5. A per-line variance elasticity, plus an optional `fit()` that
     re-estimates the location bias and the fusion weights from settled
     data. The defaults are usable without fitting.

The score matrix is the outer product of the home and away marginals.
The home_total market depends only on the home marginal.

No out-of-sample performance is guaranteed. Validate with walk-forward
backtesting before staking.
"""

import math
from typing import Any, Dict, Optional, Sequence

import numpy as np
from scipy import stats

try:
    from betting_engine.sandbox_models.base import BaseCandidateModel, DiscreteDistribution, build_universal_score_lattice
except ImportError:  # pragma: no cover
    BaseCandidateModel = object  # type: ignore

try:
    from betting_engine.sandbox_models.base import BaseCandidateModel, DiscreteDistribution, build_universal_score_lattice
except ImportError:  # pragma: no cover
    try:
        from betting_engine.distributions import DiscreteDistribution  # type: ignore
    except ImportError:
        pass  # assumed pre-loaded into execution scope


class codex_synth_ncaam_half_1_1203_043726(BaseCandidateModel):
    def __init__(
        self,
        model_id: str = "codex_synth_ncaam_half_1_1203_043726",
        version: str = "1.0.0",
        league: str = "NCAAM",
        scope: str = "half_1",
        family: str = "home_total",
    ):
        try:
            super().__init__(
                model_id=model_id,
                version=version,
                league=league,
                scope=scope,
                family=family,
            )
        except TypeError:
            try:
                super().__init__()
            except Exception:
                pass
        self.model_id = model_id
        self.version = version
        self.league = league
        self.scope = scope
        self.family = family

        # Empirical domain anchors for first-half points.
        self.anchor_home = 37.25
        self.anchor_away = 35.25
        self.half_share = 0.485  # share of full-game points scored in H1 (NCAAM)
        self.league_pace = 67.5  # possessions per 40 minutes

        # Intrinsic scoring dispersion. Var/Mean for single-team H1 points
        # is about 1.55 (SD ~ 7.6 at mu ~ 37).
        self.phi = 1.55
        # Elasticity of variance with respect to the line level. Positive
        # values widen high-line contracts (rho(line, resid) = +0.153).
        self.line_var_elasticity = 0.35
        # Target skewness of the predictive distribution.
        self.skew_target = 0.212

        # Uncertainty in the mean, expressed as SDs in points.
        self.tau_model = 4.0  # projection error of the situational model
        self.tau_line = 2.6   # noise of the line as an estimate of the mean
        self.tau_prior = 6.0  # spread of team means around the domain anchor

        # Location bias correction in points (re-estimable via fit()).
        # The positive default counters the under-side residual (-0.2035).
        self.loc_bias = 0.6

        # Situational elasticities.
        self.pace_elasticity = 1.0
        self.rest_pts_per_day = 0.25
        self.rest_saturation = 3.0

        self.max_pts = 95

    # ------------------------------------------------------------------ utils
    @staticmethod
    def _f(x: Any, default: Optional[float] = None) -> Optional[float]:
        try:
            if x is None:
                return default
            v = float(x)
            if math.isnan(v) or math.isinf(v):
                return default
            return v
        except (TypeError, ValueError):
            return default

    def _team_ratings(self, obj: Any) -> Dict[str, float]:
        out = {"attack": 1.0, "defense": 1.0}
        if isinstance(obj, dict):
            for k in ("attack", "defense"):
                v = self._f(obj.get(k), None)
                if v is not None and v > 0:
                    out[k] = v
        return out

    def _to_half(self, value: Optional[float], baseline: float) -> Optional[float]:
        """Convert a full-game figure to a first-half figure when needed."""
        if value is None or value <= 0:
            return None
        if value > 1.5 * baseline:
            return value * self.half_share
        return value

    # --------------------------------------------------------- mean structure
    def _situational_means(self, ctx: Dict[str, Any]):
        b_home = self._f(ctx.get("baseline_home"), None)
        b_away = self._f(ctx.get("baseline_away"), None)
        b_home = self._to_half(b_home, self.anchor_home) or self.anchor_home
        b_away = self._to_half(b_away, self.anchor_away) or self.anchor_away

        h_exp = self._to_half(self._f(ctx.get("home_expected"), None), b_home)
        a_exp = self._to_half(self._f(ctx.get("away_expected"), None), b_away)

        home_r = self._team_ratings(ctx.get("home"))
        away_r = self._team_ratings(ctx.get("away"))

        # Attack-vs-defense exposure, used when no direct expectation exists.
        if h_exp is None:
            h_exp = b_home * home_r["attack"] * away_r["defense"]
        if a_exp is None:
            a_exp = b_away * away_r["attack"] * home_r["defense"]

        # Tempo scaling.
        pace = None
        for k in ("pace", "tempo", "expected_pace", "possessions"):
            pace = self._f(ctx.get(k), None)
            if pace is not None and pace > 0:
                break
        if pace is not None and pace > 0:
            if pace < 50:  # given as half possessions
                pace *= 2.0
            pf = (pace / self.league_pace) ** self.pace_elasticity
            h_exp *= pf
            a_exp *= pf

        # Rest differential, smoothly saturating via tanh.
        hr = self._f(ctx.get("home_rest_days"), None)
        ar = self._f(ctx.get("away_rest_days"), None)
        if hr is not None and ar is not None:
            d = self.rest_saturation * math.tanh((hr - ar) / self.rest_saturation)
            h_exp += self.rest_pts_per_day * d * 0.5
            a_exp -= self.rest_pts_per_day * d * 0.5

        # Empirical-Bayes shrinkage toward the domain anchor.
        k = self.tau_prior ** 2 / (self.tau_prior ** 2 + self.tau_model ** 2)
        h_mu = k * h_exp + (1.0 - k) * b_home
        a_mu = k * a_exp + (1.0 - k) * b_away
        var_mean = k * self.tau_model ** 2
        return max(h_mu, 1.0), max(a_mu, 1.0), var_mean

    def _line_implied_home(self, ctx: Dict[str, Any], h_mu: float, a_mu: float):
        """Extract the line's information about the home H1 mean."""
        tl = self._f(ctx.get("total_line"), None)
        if tl is None or tl <= 0:
            tl = self._f(ctx.get("home_total_line"), None)
        if tl is None or tl <= 0:
            return None
        game_scale = h_mu + a_mu
        # A team-total line sits near one team's mean; a game total sits
        # near the sum. Pick whichever is closer in log space.
        if abs(math.log(tl / h_mu)) < abs(math.log(tl / game_scale)):
            return tl
        spread = self._f(ctx.get("spread_line"), None)
        if spread is None:
            spread = self._f(ctx.get("home_handicap"), None)
        if spread is None:
            share = h_mu / game_scale
            return tl * share
        # Convention: a negative home spread means the home team is favoured.
        return 0.5 * (tl - spread)

    # ------------------------------------------------------- distribution
    def _gamma_pmf(self, mu: float, var: float, skew: float) -> np.ndarray:
        n = self.max_pts
        grid = np.arange(n + 1, dtype=float)
        sd = math.sqrt(max(var, 1e-6))
        skew = max(skew, 1e-3)
        shape = 4.0 / (skew ** 2)
        scale = sd * skew / 2.0
        loc = mu - shape * scale
        # Continuity-corrected integer bins.
        cdf = stats.gamma.cdf(grid + 0.5, a=shape, loc=loc, scale=scale)
        lower = np.concatenate(([0.0], cdf[:-1]))
        pmf = cdf - lower
        pmf[-1] += 1.0 - cdf[-1]  # residual upper tail
        pmf = np.clip(pmf, 0.0, None)
        s = pmf.sum()
        if not np.isfinite(s) or s <= 0:
            pmf = stats.poisson.pmf(grid, mu)
            pmf[-1] += max(0.0, 1.0 - pmf.sum())
            s = pmf.sum()
        return pmf / s

    def _build(self, ctx: Dict[str, Any]):
        h_mu, a_mu, var_mean = self._situational_means(ctx)

        line_h = self._line_implied_home(ctx, h_mu, a_mu)
        if line_h is not None:
            # Precision-weighted fusion of the model and the line.
            pm = 1.0 / max(var_mean, 1e-6)
            pl = 1.0 / (self.tau_line ** 2)
            h_post = (pm * h_mu + pl * line_h) / (pm + pl)
            var_post = 1.0 / (pm + pl)
            line_ref = line_h
        else:
            h_post, var_post, line_ref = h_mu, var_mean, h_mu

        h_post = max(h_post + self.loc_bias, 1.0)

        # Line-regime variance scaling.
        lr = max(line_ref, 1.0) / self.anchor_home
        phi_eff = self.phi * lr ** self.line_var_elasticity
        h_var = phi_eff * h_post + var_post
        a_var = self.phi * a_mu + var_mean

        # Skewness of the sum of a skewed component and a normal component.
        intrinsic = phi_eff * h_post
        skew_h = self.skew_target * (intrinsic / h_var) ** 1.5
        skew_a = self.skew_target * (self.phi * a_mu / a_var) ** 1.5

        ph = self._gamma_pmf(h_post, h_var, skew_h)
        pa = self._gamma_pmf(a_mu, a_var, skew_a)
        return ph, pa

    def _make_distribution(self, ph: np.ndarray, pa: np.ndarray):
        mat = np.outer(ph, pa)
        mat = np.clip(mat, 0.0, None)
        mat /= mat.sum()
        idx_h, idx_a = np.nonzero(mat > 1e-12)
        vals = mat[idx_h, idx_a]
        vals = vals / vals.sum()
        scores = {(int(h), int(a)): float(p) for h, a, p in zip(idx_h, idx_a, vals)}
        try:
            return DiscreteDistribution.from_scores(scores)
        except (TypeError, AttributeError, ValueError):
            try:
                return DiscreteDistribution.from_scores(mat)
            except Exception:
                pass
        # Fallback: 3-way outcome distribution.
        tri = np.subtract.outer(np.arange(len(ph)), np.arange(len(pa)))
        p_home = float(mat[tri > 0].sum())
        p_draw = float(mat[tri == 0].sum())
        p_away = max(0.0, 1.0 - p_home - p_draw)
        return DiscreteDistribution.from_probabilities(p_home, p_draw, p_away)

    # ------------------------------------------------------------- public
    def predict_distribution(self, game_context: Dict[str, Any]) -> "DiscreteDistribution":
        ctx = game_context if isinstance(game_context, dict) else {}
        try:
            ph, pa = self._build(ctx)
        except Exception:
            ph = self._gamma_pmf(
                self.anchor_home,
                self.phi * self.anchor_home + self.tau_model ** 2,
                self.skew_target,
            )
            pa = self._gamma_pmf(
                self.anchor_away,
                self.phi * self.anchor_away + self.tau_model ** 2,
                self.skew_target,
            )
        return self._make_distribution(ph, pa)

    def prob_over(self, game_context: Dict[str, Any], line: float) -> float:
        """Convenience helper: P(home H1 points > line)."""
        ph, _ = self._build(game_context or {})
        grid = np.arange(len(ph))
        return float(np.clip(ph[grid > line].sum(), 0.0, 1.0))

    def fit(
        self,
        contexts: Optional[Sequence[Dict[str, Any]]] = None,
        home_points: Optional[Sequence[float]] = None,
        **kwargs: Any,
    ):
        """Optional re-estimation of the location bias and the line noise.

        loc_bias is re-estimated as the shrunken mean residual of realised
        points against the fused mean. tau_line is re-estimated from the
        realised dispersion of residuals against the line.
        """
        if not contexts or home_points is None:
            return self
        y = np.asarray(home_points, dtype=float)
        if len(y) != len(contexts) or len(y) < 10:
            return self
        old_bias = self.loc_bias
        self.loc_bias = 0.0
        fused, lines = [], []
        for c in contexts:
            h_mu, a_mu, vm = self._situational_means(c)
            lh = self._line_implied_home(c, h_mu, a_mu)
            if lh is not None:
                pm, pl = 1.0 / max(vm, 1e-6), 1.0 / self.tau_line ** 2
                fused.append((pm * h_mu + pl * lh) / (pm + pl))
                lines.append(lh)
            else:
                fused.append(h_mu)
                lines.append(np.nan)
        fused = np.asarray(fused)
        resid = y - fused
        n = len(resid)
        intrinsic_var = self.phi * float(np.mean(fused))
        shrink = n / (n + intrinsic_var / max(np.var(resid), 1e-6) * 10.0)
        self.loc_bias = float(shrink * np.mean(resid)) if np.isfinite(resid).all() else old_bias

        lines = np.asarray(lines)
        mask = np.isfinite(lines)
        if mask.sum() >= 10:
            excess = float(np.var(y[mask] - lines[mask]) - intrinsic_var)
            if excess > 0:
                self.tau_line = math.sqrt(0.5 * self.tau_line ** 2 + 0.5 * excess)
        return self