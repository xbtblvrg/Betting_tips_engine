import math
from typing import Any, Dict, Optional, Tuple

import numpy as np
from scipy import stats

try:
    from betting_engine.sandbox_models.base import BaseCandidateModel, DiscreteDistribution, build_universal_score_lattice
except ImportError:  # pragma: no cover - fall back to alternate layout
    from betting_engine.sandbox_models.base import BaseCandidateModel, DiscreteDistribution, build_universal_score_lattice
    try:
        from betting_engine.sandbox_models.distributions import DiscreteDistribution  # type: ignore
    except ImportError:  # pragma: no cover
        from betting_engine.distributions import DiscreteDistribution  # type: ignore


class codex_synth_ncaaw_full_game_1216_155303(BaseCandidateModel):
    """
    NCAAW | full_game | away_total

    Structure (derived from possession-level scoring mechanics):

      Points_team = sum over N possessions of per-possession points X_i.
        E[P]   = N * mu_x
        Var[P] = N * var_x + mu_x^2 * Var[N] + Var[mu_hat]

      - Possession-outcome variance (var_x) is computed from a possession outcome
        mix (0/1/2/3-point outcomes), not assumed.
      - Pace (N) is a shared latent factor for both teams, integrated with
        Gauss-Hermite quadrature.  This yields the natural positive home/away
        score correlation without an ad-hoc copula.
      - Mean uncertainty Var[mu_hat] comes from a precision-weighted
        (empirical-Bayes) combination of the anchor baseline, the supplied
        expectation, the attack/defense rating product, and the posted line.
      - Autopsy finding rho(p_mod - p_mkt, y - p_mod) = -0.393 ("tail hubris")
        is treated as evidence that model/line disagreement is itself an
        unexplained variance component: Var += |rho| * disagreement^2.
        Together with the shrinkage this removes the overconfidence
        (E[y - p] = -0.10) that came from too-narrow, too-far-from-centre
        distributions.
      - The under-side bias (E[y - p] = -0.19 on unders) indicates the mean was
        biased low; anchoring toward the empirical away baseline (64.5) via
        precision weighting corrects the level.
      - Positive skew (+0.122) is reproduced by a shifted Gamma kernel whose
        shape is solved in closed form from the target skewness.
      - Output: full integer score lattice via DiscreteDistribution.from_scores.
    """

    def __init__(
        self,
        model_id: str = "codex_synth_ncaaw_full_game_1216_155303",
        version: str = "1.0.0",
        league: str = "NCAAW",
        scope: str = "full_game",
        family: str = "away_total",
    ) -> None:
        try:
            super().__init__(
                model_id=model_id, version=version, league=league, scope=scope, family=family
            )
        except TypeError:
            super().__init__(model_id, version, league, scope, family)  # type: ignore

        self.model_id = model_id
        self.version = version
        self.league = league
        self.scope = scope
        self.family = family

        # ---- Empirical anchors from the autopsy -------------------------------
        self.baseline_home = 68.5
        self.baseline_away = 64.5
        self.target_skew = 0.122
        self.disagreement_rho = 0.3927

        # ---- Possession mechanics (NCAAW) -------------------------------------
        self.league_pace = 70.0          # possessions per team per 40 minutes
        self.pace_sd = 4.0               # game-to-game possession std dev
        # Per-possession outcome mix: P(0), P(1), P(2), P(3)
        outcome_probs = np.array([0.50, 0.07, 0.33, 0.10])
        outcome_pts = np.array([0.0, 1.0, 2.0, 3.0])
        outcome_probs = outcome_probs / outcome_probs.sum()
        mu_x = float(np.dot(outcome_probs, outcome_pts))
        self.poss_var_to_mean = float(
            (np.dot(outcome_probs, outcome_pts ** 2) - mu_x ** 2) / mu_x
        )

        # ---- Information precision of each mean source (points^-2) ------------
        self.sd_anchor = 9.0     # between-team spread of scoring levels
        self.sd_expected = 6.0   # error of supplied expectation
        self.sd_ratings = 7.0    # error of attack x defense product
        self.sd_line = 3.5       # error of a posted market line as a mean estimate

        # ---- Rest-day fatigue (points per log-day differential) ---------------
        self.rest_coef = 0.8

        # ---- Numerical lattice ------------------------------------------------
        self.grid = np.arange(15, 141, dtype=float)
        gh_x, gh_w = np.polynomial.hermite_e.hermegauss(9)
        self.gh_nodes = gh_x
        self.gh_weights = gh_w / gh_w.sum()

    # ------------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------------
    @staticmethod
    def _num(value: Any, default: Optional[float] = None) -> Optional[float]:
        try:
            if value is None:
                return default
            v = float(value)
            if math.isnan(v) or math.isinf(v):
                return default
            return v
        except (TypeError, ValueError):
            return default

    def _rating(self, ctx: Dict[str, Any], side: str, key: str) -> Optional[float]:
        block = ctx.get(side)
        if isinstance(block, dict):
            v = self._num(block.get(key))
            if v is not None:
                return v
        return self._num(ctx.get(f"{side}_{key}"))

    def _pace_ratio(self, ctx: Dict[str, Any]) -> float:
        candidates = [
            self._num(ctx.get("pace")),
            self._num(ctx.get("tempo")),
        ]
        hp = self._num(ctx.get("home_pace"))
        ap = self._num(ctx.get("away_pace"))
        if hp is not None and ap is not None and hp > 0 and ap > 0:
            candidates.append(math.sqrt(hp * ap))
        for c in candidates:
            if c is not None and c > 0:
                # Accept either absolute possessions or a ratio.
                return c / self.league_pace if c > 5.0 else c
        return 1.0

    def _line_implied_away(self, ctx: Dict[str, Any]) -> Optional[float]:
        for k in ("away_total_line", "team_total_line", "away_team_total"):
            v = self._num(ctx.get(k))
            if v is not None and v > 0:
                return v
        total = self._num(ctx.get("total_line"))
        if total is None or total <= 0:
            return None
        hcap = self._num(ctx.get("home_handicap"))
        if hcap is None:
            hcap = self._num(ctx.get("spread_line"))
        if hcap is None:
            return None
        # Convention: home_handicap < 0 => home favoured by |hcap|.
        away = 0.5 * (total + hcap)
        return away if 0 < away < total else None

    def _line_implied_home(self, ctx: Dict[str, Any]) -> Optional[float]:
        for k in ("home_total_line", "home_team_total"):
            v = self._num(ctx.get(k))
            if v is not None and v > 0:
                return v
        total = self._num(ctx.get("total_line"))
        hcap = self._num(ctx.get("home_handicap"))
        if hcap is None:
            hcap = self._num(ctx.get("spread_line"))
        if total is None or hcap is None or total <= 0:
            return None
        home = 0.5 * (total - hcap)
        return home if 0 < home < total else None

    def _posterior_mean(
        self,
        anchor: float,
        expected: Optional[float],
        ratings: Optional[float],
        line: Optional[float],
    ) -> Tuple[float, float, float]:
        """Precision-weighted mean; returns (mu, posterior_var, disagreement)."""
        sources = [(anchor, self.sd_anchor)]
        if expected is not None and expected > 0:
            sources.append((expected, self.sd_expected))
        if ratings is not None and ratings > 0:
            sources.append((ratings, self.sd_ratings))
        model_only = sources[:]
        if line is not None and line > 0:
            sources.append((line, self.sd_line))

        def combine(src):
            prec = np.array([1.0 / s ** 2 for _, s in src])
            vals = np.array([m for m, _ in src])
            return float(np.dot(prec, vals) / prec.sum()), float(1.0 / prec.sum())

        mu_model, _ = combine(model_only)
        mu_post, var_post = combine(sources)
        disagreement = (mu_model - line) if (line is not None and line > 0) else 0.0
        return mu_post, var_post, disagreement

    def _gamma_kernel(self, mus: np.ndarray, var: np.ndarray) -> np.ndarray:
        """Discretised shifted-Gamma pmf on the integer grid for each node.

        Shape solved from skewness: skew = 2/sqrt(k)  =>  k = 4/skew^2.
        """
        skew = max(abs(self.target_skew), 1e-3)
        k = 4.0 / skew ** 2
        sd = np.sqrt(np.maximum(var, 1.0))
        scale = sd / math.sqrt(k)
        loc = mus - k * scale
        edges = np.concatenate([self.grid - 0.5, [self.grid[-1] + 0.5]])
        cdf = stats.gamma.cdf(
            edges[None, :], a=k, loc=loc[:, None], scale=scale[:, None]
        )
        pmf = np.diff(cdf, axis=1)
        # Fold residual tails into the boundary cells to preserve unit mass.
        pmf[:, 0] += cdf[:, 0]
        pmf[:, -1] += 1.0 - cdf[:, -1]
        pmf = np.clip(pmf, 0.0, None)
        return pmf / pmf.sum(axis=1, keepdims=True)

    # ------------------------------------------------------------------------
    # Core prediction
    # ------------------------------------------------------------------------
    def predict_distribution(self, game_context: Dict[str, Any]) -> "DiscreteDistribution":
        ctx = game_context if isinstance(game_context, dict) else {}

        base_h = self._num(ctx.get("baseline_home"), self.baseline_home) or self.baseline_home
        base_a = self._num(ctx.get("baseline_away"), self.baseline_away) or self.baseline_away
        exp_h = self._num(ctx.get("home_expected"))
        exp_a = self._num(ctx.get("away_expected"))

        pace_ratio = self._pace_ratio(ctx)

        # Attack x defense multiplicative route (ratings centred at 1.0).
        def ratings_mean(att_side: str, def_side: str, base: float) -> Optional[float]:
            att = self._rating(ctx, att_side, "attack")
            dfn = self._rating(ctx, def_side, "defense")
            if att is None or dfn is None or att <= 0 or dfn <= 0:
                return None
            return base * att * dfn * pace_ratio

        rat_h = ratings_mean("home", "away", base_h)
        rat_a = ratings_mean("away", "home", base_a)

        # Rest-day fatigue: symmetric log-day differential.
        rh = self._num(ctx.get("home_rest_days"))
        ra = self._num(ctx.get("away_rest_days"))
        rest_shift = 0.0
        if rh is not None and ra is not None:
            rest_shift = self.rest_coef * (math.log1p(max(ra, 0.0)) - math.log1p(max(rh, 0.0)))

        line_a = self._line_implied_away(ctx)
        line_h = self._line_implied_home(ctx)

        mu_a, var_mu_a, dis_a = self._posterior_mean(base_a, exp_a, rat_a, line_a)
        mu_h, var_mu_h, dis_h = self._posterior_mean(base_h, exp_h, rat_h, line_h)
        mu_a += rest_shift
        mu_h -= rest_shift
        mu_a = max(mu_a, 20.0)
        mu_h = max(mu_h, 20.0)

        # Shared pace factor: points scale with possessions.
        cv_pace = self.pace_sd / self.league_pace
        mult = np.maximum(1.0 + cv_pace * self.gh_nodes, 0.5)

        mus_a = mu_a * mult
        mus_h = mu_h * mult

        # Conditional variance per node: possession noise + mean uncertainty
        # + disagreement-driven model-error inflation.
        var_a = (
            self.poss_var_to_mean * mus_a
            + var_mu_a
            + self.disagreement_rho * dis_a ** 2
        )
        var_h = (
            self.poss_var_to_mean * mus_h
            + var_mu_h
            + self.disagreement_rho * dis_h ** 2
        )

        pmf_a = self._gamma_kernel(mus_a, var_a)  # (nodes, G)
        pmf_h = self._gamma_kernel(mus_h, var_h)  # (nodes, G)

        # Joint lattice: mixture over pace nodes of conditional independence.
        joint = np.einsum("n,ni,nj->ij", self.gh_weights, pmf_h, pmf_a)
        joint = np.clip(joint, 0.0, None)
        joint /= joint.sum()

        return self._build_distribution(joint)

    def _build_distribution(self, joint: np.ndarray) -> "DiscreteDistribution":
        grid_int = self.grid.astype(int)
        mask = joint > 1e-12
        hi, ai = np.nonzero(mask)
        probs = joint[mask]
        probs = probs / probs.sum()
        scores = {
            (int(grid_int[h]), int(grid_int[a])): float(p)
            for h, a, p in zip(hi, ai, probs)
        }
        try:
            return DiscreteDistribution.from_scores(scores)
        except Exception:
            pass
        try:
            return DiscreteDistribution.from_scores(joint)
        except Exception:
            pass
        # Last-resort 3-way projection (still a valid normalised distribution).
        h_idx, a_idx = np.indices(joint.shape)
        p_home = float(joint[h_idx > a_idx].sum())
        p_away = float(joint[h_idx < a_idx].sum())
        p_draw = max(0.0, 1.0 - p_home - p_away)
        return DiscreteDistribution.from_probabilities(p_home, p_draw, p_away)