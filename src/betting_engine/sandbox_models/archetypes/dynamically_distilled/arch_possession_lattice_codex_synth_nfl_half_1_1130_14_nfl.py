import math
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
from scipy import optimize

from betting_engine.sandbox_models.base import BaseCandidateModel, DiscreteDistribution, build_universal_score_lattice

try:
    from betting_engine.sandbox_models.base import BaseCandidateModel, DiscreteDistribution, build_universal_score_lattice
except ImportError:  # DiscreteDistribution is pre-loaded into execution scope
    pass


class codex_synth_nfl_half_1_1130_142803(BaseCandidateModel):
    """
    NFL | half_1 | spreads: drive-resolved compound scoring model.

    Mechanics
    ---------
    A first half contains a finite number of possessions per team (N). Each
    drive ends in a touchdown (value 6/7/8 for PAT/2pt outcomes), a field goal
    (3), or no score. Each team's half score is therefore the N-fold
    convolution of a per-drive point pmf. This puts mass on the 3/7/10
    increments directly and gives positive skew. The possession count is
    finite, so counts are binomial-like rather than Poisson, which reproduces
    the empirical dispersion index (~4.55) instead of the larger value a
    Poisson process would give.

    Calibration (removes overconfidence and tail hubris)
    ----------------------------------------------------
    1. Reliability shrinkage: situational expectations are shrunk toward the
       empirical half baselines in log space (exponent kappa < 1). This
       reduces the line-magnitude and odds-gradient residual drift.
    2. Parameter-uncertainty integration: each team's log-mean is integrated
       over a Gaussian (Gauss-Hermite quadrature). The uncertainty width grows
       with |log(expected / baseline)|. Large deviations from the baseline
       therefore produce wider, less confident distributions. This addresses
       rho(p_model - p_mkt, residual) < 0.
    3. Shared possession count: N is common to both teams, which induces the
       positive score correlation of game pace.
    4. Variance budgeting: the per-drive TD/FG mix is solved in closed form so
       that the total marginal dispersion, after adding the pace and parameter
       mixing variance, matches the target dispersion index.

    No bookmaker prices or lines enter the forecast.
    """

    def __init__(
        self,
        model_id: str = "codex_synth_nfl_half_2_1201_124140",
        version: str = "1.0.0",
        league: str = "NFL",
        scope: str = "half_1",
        family: str = "spreads",
    ):
        try:
            super().__init__(
                model_id=model_id, version=version, league=league,
                scope=scope, family=family,
            )
        except TypeError:
            super().__init__(model_id, version, league, scope, family)

        self.model_id = model_id
        self.version = version
        self.league = league
        self.scope = scope
        self.family = family

        # Empirical half-1 anchors from the segment autopsy.
        self.baseline_home = 12.25
        self.baseline_away = 10.75
        self.target_dispersion = 4.553

        # Possession structure: about 11 drives per team per game, so about
        # 5.5 per half.
        self.drives_mean = 5.5
        self.drives_sd = 0.85
        # Touchdown value pmf over {6, 7, 8}: missed or failed try, PAT, 2pt.
        self.td_value_probs = np.array([0.055, 0.915, 0.030])
        # Share of full-game scoring in the first half, used only when the
        # inputs arrive on a full-game scale.
        self.first_half_share = 0.49

        # Calibration parameters. The defaults are tuned to counter the
        # observed overconfidence; fit() refines them on history.
        self.kappa = 0.62          # reliability exponent on situational signal
        self.sigma0 = 0.11         # base log-mean uncertainty
        self.sigma1 = 0.55         # uncertainty growth per unit |log deviation|
        self.rest_coef = 0.0045    # log-mean shift per rest-day differential
        self.wind_coef = 0.0065    # log-mean reduction per mph above wind_ref
        self.wind_ref = 12.0
        self.dome_coef = 0.025

        self._gh_order = 5
        nodes, weights = np.polynomial.hermite_e.hermegauss(self._gh_order)
        self._gh_nodes = nodes
        self._gh_weights = weights / weights.sum()

    # ------------------------------------------------------------------ #
    # Feature handling
    # ------------------------------------------------------------------ #
    @staticmethod
    def _num(x: Any, default: float) -> float:
        try:
            v = float(x)
            return v if math.isfinite(v) else default
        except (TypeError, ValueError):
            return default

    def _rating(self, side: Any, key: str) -> float:
        """Multiplicative attack/defense rating. 1.0 means neutral."""
        if isinstance(side, dict):
            v = self._num(side.get(key), 1.0)
            if v > 0:
                return v
        return 1.0

    def _expected_means(
        self, ctx: Dict[str, Any]
    ) -> Tuple[float, float, float, float, float]:
        b_h = self._num(ctx.get("baseline_home"), self.baseline_home)
        b_a = self._num(ctx.get("baseline_away"), self.baseline_away)
        if b_h <= 0:
            b_h = self.baseline_home
        if b_a <= 0:
            b_a = self.baseline_away

        e_h = self._num(ctx.get("home_expected"), b_h)
        e_a = self._num(ctx.get("away_expected"), b_a)
        # Inputs delivered on a full-game scale are rescaled to the half.
        if e_h > 1.6 * b_h or e_a > 1.6 * b_a:
            e_h *= self.first_half_share
            e_a *= self.first_half_share
        e_h = e_h if e_h > 0 else b_h
        e_a = e_a if e_a > 0 else b_a

        home, away = ctx.get("home"), ctx.get("away")
        e_h *= self._rating(home, "attack") / self._rating(away, "defense")
        e_a *= self._rating(away, "attack") / self._rating(home, "defense")

        # Shrink the situational signal toward the empirical anchors.
        dev_h = math.log(e_h / b_h)
        dev_a = math.log(e_a / b_a)
        lh = math.log(b_h) + self.kappa * dev_h
        la = math.log(b_a) + self.kappa * dev_a

        rest_diff = self._num(ctx.get("home_rest_days"), 7.0) - self._num(
            ctx.get("away_rest_days"), 7.0
        )
        rest_diff = math.tanh(rest_diff / 7.0) * 7.0  # bounded smooth response
        lh += self.rest_coef * rest_diff
        la -= self.rest_coef * rest_diff

        is_dome = bool(ctx.get("is_dome", False)) or str(
            ctx.get("venue", "")
        ).lower() in ("dome", "indoor", "retractable_closed")
        if is_dome:
            lh += self.dome_coef
            la += self.dome_coef
        else:
            wind = self._num(ctx.get("wind_speed"), 0.0)
            excess = max(wind - self.wind_ref, 0.0)
            lh -= self.wind_coef * excess
            la -= self.wind_coef * excess

        sig_h = self.sigma0 + self.sigma1 * abs(dev_h)
        sig_a = self.sigma0 + self.sigma1 * abs(dev_a)

        pace = self._num(ctx.get("pace", ctx.get("tempo")), 1.0)
        pace = pace if pace > 0 else 1.0
        if pace > 10:  # plays-per-game style input; normalise to about 1
            pace = pace / 64.0
        n_bar = self.drives_mean * pace ** 0.5

        return lh, la, sig_h, sig_a, n_bar

    # ------------------------------------------------------------------ #
    # Core distribution engine (vectorised, closed form per drive)
    # ------------------------------------------------------------------ #
    def _drive_pmf(self, m: float, disp: float) -> np.ndarray:
        """Per-drive pmf on 0..8 with mean m and per-drive dispersion disp."""
        v = np.array([6.0, 7.0, 8.0])
        ev = float(self.td_value_probs @ v)
        ev2 = float(self.td_value_probs @ (v * v))
        # Solve the moments: a*ev + 3b = m and a*ev2 + 9b = disp*m + m^2.
        denom = ev2 - 3.0 * ev
        a = (disp * m + m * m - 3.0 * m) / denom
        # Project onto the feasible simplex (b >= 0, a + b <= 1, a >= 0).
        a_hi = m / ev
        a_lo = max(0.0, (m - 3.0) / (ev - 3.0))
        a = min(max(a, a_lo), a_hi)
        b = max((m - a * ev) / 3.0, 0.0)
        z = max(1.0 - a - b, 0.0)
        pmf = np.zeros(9)
        pmf[0] = z
        pmf[3] += b
        pmf[6:9] += a * self.td_value_probs
        return pmf / pmf.sum()

    @staticmethod
    def _power(pmf: np.ndarray, n: int, length: int) -> np.ndarray:
        out = np.zeros(length)
        out[0] = 1.0
        base = pmf
        k = n
        while k > 0:  # binary exponentiation by convolution
            if k & 1:
                out = np.convolve(out, base)[:length]
            k >>= 1
            if k:
                base = np.convolve(base, base)[:length]
        return out

    def _score_matrix(
        self, lh: float, la: float, sig_h: float, sig_a: float,
        n_bar: float, disp: float,
    ) -> np.ndarray:
        n_lo = max(1, int(math.floor(n_bar - 3.0 * self.drives_sd)))
        n_hi = max(n_lo + 1, int(math.ceil(n_bar + 3.0 * self.drives_sd)))
        ns = np.arange(n_lo, n_hi + 1)
        wn = np.exp(-0.5 * ((ns - n_bar) / self.drives_sd) ** 2)
        wn /= wn.sum()
        length = 8 * n_hi + 1

        # Variance budget: remove the between-component variance from the
        # target so the overall mixture reproduces the empirical dispersion.
        cv_n2 = (self.drives_sd / n_bar) ** 2

        joint = np.zeros((length, length))
        for n, w in zip(ns, wn):
            mh = np.zeros(length)
            ma = np.zeros(length)
            for z, gw in zip(self._gh_nodes, self._gh_weights):
                for lmu, sig, acc in ((lh, sig_h, mh), (la, sig_a, ma)):
                    mu = math.exp(lmu + sig * z - 0.5 * sig * sig)
                    extra = mu * (cv_n2 + sig * sig)
                    d_in = max(disp - extra, 1.0)
                    acc += gw * self._power(
                        self._drive_pmf(mu / n, d_in), int(n), length
                    )
            joint += w * np.outer(mh, ma)

        joint = np.clip(joint, 0.0, None)
        s = joint.sum()
        return joint / s if s > 0 else joint

    # ------------------------------------------------------------------ #
    # Public interface
    # ------------------------------------------------------------------ #
    def _build_matrix(self, ctx: Dict[str, Any]) -> np.ndarray:
        lh, la, sh, sa, n_bar = self._expected_means(ctx)
        return self._score_matrix(lh, la, sh, sa, n_bar, self.target_dispersion)

    @staticmethod
    def _to_distribution(mat: np.ndarray):
        idx = np.argwhere(mat > 1e-10)
        probs = mat[idx[:, 0], idx[:, 1]]
        probs = probs / probs.sum()
        scores = {
            (int(h), int(a)): float(p) for (h, a), p in zip(idx, probs)
        }
        try:
            return DiscreteDistribution.from_scores(scores)
        except Exception:
            pass
        try:
            return DiscreteDistribution.from_scores(mat)
        except Exception:
            pass
        h = np.arange(mat.shape[0])[:, None]
        a = np.arange(mat.shape[1])[None, :]
        margin = h - a
        p_home = float(mat[margin > 0].sum())
        p_draw = float(mat[margin == 0].sum())
        p_away = max(1.0 - p_home - p_draw, 0.0)
        tot = p_home + p_draw + p_away
        return DiscreteDistribution.from_probabilities(
            p_home / tot, p_draw / tot, p_away / tot
        )

    def predict_distribution(self, game_context: Dict[str, Any]) -> "DiscreteDistribution":
        ctx = game_context if isinstance(game_context, dict) else {}
        try:
            mat = self._build_matrix(ctx)
            if not np.all(np.isfinite(mat)) or mat.sum() <= 0:
                raise FloatingPointError
        except Exception:
            mat = self._score_matrix(
                math.log(self.baseline_home), math.log(self.baseline_away),
                self.sigma0, self.sigma0, self.drives_mean,
                self.target_dispersion,
            )
        return self._to_distribution(mat)

    # ------------------------------------------------------------------ #
    # Optional calibration on settled history (not required for inference)
    # ------------------------------------------------------------------ #
    def fit(self, games: Optional[List[Dict[str, Any]]] = None, **_: Any):
        """
        Maximise out-of-sample-style margin log-likelihood on settled
        first-half results. Each game dict needs 'home_score' and
        'away_score' (half 1) plus the context features.
        """
        if not games:
            return self
        rows = []
        for g in games:
            hs, as_ = g.get("home_score"), g.get("away_score")
            if hs is None or as_ is None:
                continue
            rows.append((g, int(self._num(hs, -1)), int(self._num(as_, -1))))
        rows = [r for r in rows if r[1] >= 0 and r[2] >= 0]
        if len(rows) < 30:
            return self

        scores_h = np.array([r[1] for r in rows], dtype=float)
        scores_a = np.array([r[2] for r in rows], dtype=float)
        pooled = np.concatenate([scores_h, scores_a])
        if pooled.mean() > 0:
            self.target_dispersion = float(pooled.var() / pooled.mean())
        self.baseline_home = float(scores_h.mean()) or self.baseline_home
        self.baseline_away = float(scores_a.mean()) or self.baseline_away

        def nll(theta: np.ndarray) -> float:
            k, s0, s1 = theta
            if not (0.0 < k <= 1.0 and 0.0 < s0 < 0.6 and 0.0 <= s1 < 3.0):
                return 1e9
            self.kappa, self.sigma0, self.sigma1 = k, s0, s1
            ll = 0.0
            for g, hs, as_ in rows:
                mat = self._build_matrix(g)
                h = np.arange(mat.shape[0])[:, None]
                a = np.arange(mat.shape[1])[None, :]
                p = float(mat[(h - a) == (hs - as_)].sum())
                ll += math.log(max(p, 1e-12))
            return -ll / len(rows)

        start = np.array([self.kappa, self.sigma0, self.sigma1])
        try:
            res = optimize.minimize(
                nll, start, method="Nelder-Mead",
                options={"maxiter": 120, "xatol": 1e-3, "fatol": 1e-5},
            )
            best = res.x if res.success or res.fun < nll(start) else start
        except Exception:
            best = start
        self.kappa, self.sigma0, self.sigma1 = (float(x) for x in best)
        return self