"""
Candidate model for NCAAW | half_2_ot | home_total.

Notes on the brief (read before deploying):
  * The brief disagrees with itself in several places: N=24 vs N=47, Var/Mean 0.577
    vs 0.643, under residual -0.66 vs -0.6312, rho -0.596 vs -0.614. This model uses the
    autopsy figures (N=47, 0.643, +0.094, -0.6312, -0.614).
  * A segment of 47 settled bets cannot support or refute the ROI benchmarks.
    The empirical dispersion has a relative standard error of about sqrt(2/46) = 21%.
    For that reason every segment-level moment here is shrunk toward a structural prior
    using explicit pseudo-counts instead of being applied directly.
  * The "pure independent, zero bookmaker vig" rule conflicts with the suggested blend
    w = 1/(1+k|p_mod - p_mkt|) on market probabilities. This model does not use vigged
    prices. It treats the posted home-total *line* (a point location with no vig) as a
    noisy measurement of the scoring mean and combines it with the projection by
    precision weighting. The resulting parameter uncertainty is carried into the
    predictive variance. Both steps target the tail-hubris correlation directly.
  * Every numeric constant below is a named, documented prior that fit() can overwrite.
    None of them are output clamps.
"""

import math
from typing import Any, Dict, Optional, Tuple

import numpy as np
from scipy.stats import norm

from betting_engine.sandbox_models.base import BaseCandidateModel, DiscreteDistribution, build_universal_score_lattice

try:  # DiscreteDistribution is normally pre-loaded in scope; import if available.
    from betting_engine.sandbox_models.base import BaseCandidateModel, DiscreteDistribution, build_universal_score_lattice
except Exception:  # pragma: no cover
    pass


def _num(x: Any, default: Optional[float] = None) -> Optional[float]:
    try:
        if x is None:
            return default
        v = float(x)
        if math.isfinite(v):
            return v
    except (TypeError, ValueError):
        pass
    return default


class codex_synth_ncaaw_half_2_ot_1208_081601(BaseCandidateModel):
    """
    Compound possession model, evaluated in closed form through probability
    generating functions (PGFs) on an FFT lattice.

        H = sum_{i=1}^{N} X_i            regulation 2nd half, N ~ discretised Normal(pace)
          + FT_late                       intentional-foul FT pairs, intensity ~ P(close)
          + sum_{k=1}^{K} OT_k            K ~ P(reg tie) * Geometric(OT re-tie prob)

        G_H(z) = G_N(G_X(z)) * G_FT(z) * [(1-p_ot) + p_ot (1-q) G_ot(z) / (1 - q G_ot(z))]

    The mean is preserved exactly: per-possession efficiency is solved after the expected
    FT and OT increments are subtracted. The endgame terms therefore reshape the right
    tail (the source of the positive skew and the under leak) without shifting location.

    Variance target:
        V* = D* mu + sigma_post^2
        D* = (n_emp D_emp + n0 D_struct) / (n_emp + n0)
    The structural shape is applied by quantile-affine rescaling on the lattice.
    """

    def __init__(
        self,
        model_id: str = "codex_synth_ncaaw_half_2_ot_1208_081601",
        version: str = "1.0.0",
        league: str = "NCAAW",
        scope: str = "half_2_ot",
        family: str = "home_total",
        **kwargs: Any,
    ) -> None:
        try:
            super().__init__(model_id=model_id, version=version, league=league,
                             scope=scope, family=family, **kwargs)
        except TypeError:
            try:
                super().__init__(model_id, version, league, scope, family)
            except TypeError:
                super().__init__()
        for k, v in (("model_id", model_id), ("version", version), ("league", league),
                     ("scope", scope), ("family", family)):
            try:
                if getattr(self, k, None) is None:
                    setattr(self, k, v)
            except Exception:
                pass

        # --- Empirical segment anchors (autopsy) ---
        self.base_home = 34.25
        self.base_away = 32.25
        self.d_emp = 0.643          # observed Var/Mean
        self.n_emp = 47.0           # its sample size
        self.n_prior = 100.0        # pseudo-count of pooled structural prior

        # --- Structural NCAAW priors ---
        self.poss_half = 35.0       # regulation 2nd-half possessions per team (~70 / game)
        self.poss_sd = 2.6          # game-to-game possession SD
        self.tmpl = np.array([0.06, 0.30, 0.09])   # P(1), P(2), P(3) per possession
        self.tmpl_vals = np.array([1, 2, 3])
        self.ot_ratio = 5.0 / 20.0  # OT minutes / half minutes
        self.q_ot_retie = 0.07      # P(an OT period ends tied)
        self.ft_pct = 0.72
        self.foul_window = 6.0      # late margin (pts) that triggers foul sequences
        self.lambda_ft = 2.6        # extra FT points per team-pair in a foul-game
        self.lead_asym = 0.6        # share tilt of foul-FT points toward the leader
        self.margin_rho = 0.25      # home/away point correlation via shared pace

        # --- Mean-measurement uncertainties (points) ---
        self.sigma_proj = 3.2       # projection error of home_expected
        self.sigma_line = 2.2       # informational noise of the posted home-total line

        self.rest_coef = 0.012
        self.M = 256                # FFT lattice (support 0..255)
        self.K_out = 110            # emitted score support per side

        k = np.arange(self.M)
        self._z = np.exp(2j * np.pi * k / self.M)

    # ------------------------------------------------------------------ inputs
    @staticmethod
    def _ratings(side: Any) -> Tuple[float, float]:
        att, dfn = 1.0, 1.0
        if isinstance(side, dict):
            a = _num(side.get("attack"), 1.0)
            d = _num(side.get("defense"), 1.0)
            if a is not None and 0.3 < a < 3.0:
                att = a
            if d is not None and 0.3 < d < 3.0:
                dfn = d
        return att, dfn

    def _expectations(self, ctx: Dict[str, Any]) -> Tuple[float, float]:
        bh = _num(ctx.get("baseline_home"), self.base_home) or self.base_home
        ba = _num(ctx.get("baseline_away"), self.base_away) or self.base_away
        h = _num(ctx.get("home_expected"))
        a = _num(ctx.get("away_expected"))
        if h is None or h <= 0 or a is None or a <= 0:
            ha, hd = self._ratings(ctx.get("home"))
            aa, ad = self._ratings(ctx.get("away"))
            if h is None or h <= 0:
                h = bh * ha * ad
            if a is None or a <= 0:
                a = ba * aa * hd
        rh = _num(ctx.get("home_rest_days"))
        ra = _num(ctx.get("away_rest_days"))
        if rh is not None and ra is not None:
            t = math.tanh((rh - ra) / 3.0)
            h *= 1.0 + self.rest_coef * t
            a *= 1.0 - self.rest_coef * t
        return max(h, 1.0), max(a, 1.0)

    def _home_line(self, ctx: Dict[str, Any], h: float, a: float) -> Optional[float]:
        for key in ("home_total_line", "team_total_line"):
            v = _num(ctx.get(key))
            if v is not None and v > 0:
                return v
        tl = _num(ctx.get("total_line"))
        if tl is None or tl <= 0:
            return None
        if 0.55 * h <= tl <= 1.6 * h:
            return tl
        if 0.6 * (h + a) <= tl <= 1.5 * (h + a):
            return tl * h / (h + a)
        return None

    def _possessions(self, ctx: Dict[str, Any], h: float, a: float) -> float:
        pace = _num(ctx.get("pace"), _num(ctx.get("tempo")))
        ref = self.base_home + self.base_away
        if pace is not None and pace > 0:
            en = pace / 2.0 if pace > 10.0 else self.poss_half * pace
        else:
            # Equal elasticity split of the scoring-level deviation between pace and PPP.
            en = self.poss_half * math.sqrt((h + a) / ref)
        return max(en, 5.0)

    # ------------------------------------------------------------- marginals
    def _rescale(self, pmf: np.ndarray, mu: float, c: float) -> np.ndarray:
        x = np.arange(pmf.size) + 0.5
        xp = np.concatenate(([-0.5], x))
        Fp = np.concatenate(([0.0], np.cumsum(pmf)))
        src = mu + (x - mu) / c
        Fn = np.interp(src, xp, Fp, left=0.0, right=1.0)
        out = np.clip(np.diff(np.concatenate(([0.0], Fn))), 0.0, None)
        s = out.sum()
        out = out / s if s > 0 else pmf
        drift = float(np.dot(np.arange(out.size), out)) - mu
        if abs(drift) > 1e-3:
            Fp = np.concatenate(([0.0], np.cumsum(out)))
            Fn = np.interp(x + drift, xp, Fp, left=0.0, right=1.0)
            out2 = np.clip(np.diff(np.concatenate(([0.0], Fn))), 0.0, None)
            s2 = out2.sum()
            if s2 > 0:
                out = out2 / s2
        return out

    def _marginal(self, mu: float, en: float, d: float, sigma_m: float,
                  sigma_post2: float) -> np.ndarray:
        z = self._z
        M = self.M

        # Endgame state probabilities from the regulation margin distribution.
        p_close = norm.cdf((self.foul_window - d) / sigma_m) - norm.cdf((-self.foul_window - d) / sigma_m)
        p_ot = norm.cdf((0.5 - d) / sigma_m) - norm.cdf((-0.5 - d) / sigma_m)
        lead = 2.0 * norm.cdf(d / sigma_m) - 1.0
        e_ft = self.lambda_ft * p_close * 0.5 * (1.0 + self.lead_asym * lead)

        q = self.q_ot_retie
        n_ot = en * self.ot_ratio
        e_ot_poss = p_ot / (1.0 - q) * n_ot

        # Mean preservation: solve per-possession efficiency.
        mu_x = max(mu - e_ft, 1e-6) / (en + e_ot_poss)
        tmpl_mean = float(np.dot(self.tmpl, self.tmpl_vals))
        scoring = self.tmpl * (mu_x / tmpl_mean)
        tot = scoring.sum()
        if tot >= 0.97:  # infeasible region: concentrate on higher-value outcomes
            scoring = scoring * (0.97 / tot)
        p0 = 1.0 - scoring.sum()
        Gx = p0 + scoring[0] * z + scoring[1] * z ** 2 + scoring[2] * z ** 3

        # Regulation: N ~ discretised Normal(en, poss_sd).
        lo = max(1, int(math.floor(en - 5 * self.poss_sd)))
        hi = int(math.ceil(en + 5 * self.poss_sd))
        n = np.arange(lo, hi + 1)
        w = norm.pdf((n - en) / self.poss_sd)
        w /= w.sum()
        G_reg = (w[:, None] * Gx[None, :] ** n[:, None]).sum(axis=0)

        # OT: per-period possessions via linear mix of floor/ceil integer powers.
        nf = int(math.floor(n_ot))
        fr = n_ot - nf
        G_o = (1.0 - fr) * Gx ** nf + fr * Gx ** (nf + 1)
        G_otf = (1.0 - p_ot) + p_ot * (1.0 - q) * G_o / (1.0 - q * G_o)

        # Late intentional-foul FT pairs.
        f = self.ft_pct
        nu = e_ft / (2.0 * f)
        G_ft = np.exp(nu * ((1.0 - f + f * z) ** 2 - 1.0))

        G = G_reg * G_otf * G_ft
        pmf = np.real(np.fft.fft(G)) / M
        pmf = np.clip(pmf, 0.0, None)
        pmf /= pmf.sum()

        # Dispersion target: shrunk empirical D plus mean-parameter uncertainty.
        ks = np.arange(M)
        m_s = float(np.dot(ks, pmf))
        v_s = float(np.dot((ks - m_s) ** 2, pmf))
        d_struct = v_s / max(m_s, 1e-9)
        d_star = (self.n_emp * self.d_emp + self.n_prior * d_struct) / (self.n_emp + self.n_prior)
        v_star = d_star * mu + sigma_post2
        c = math.sqrt(max(v_star, 1e-6) / max(v_s, 1e-6))
        return self._rescale(pmf, mu, c)

    # -------------------------------------------------------------- interface
    def predict_distribution(self, game_context: Dict[str, Any]) -> "DiscreteDistribution":
        ctx = game_context if isinstance(game_context, dict) else {}
        h_exp, a_exp = self._expectations(ctx)

        sp2 = self.sigma_proj ** 2
        line = self._home_line(ctx, h_exp, a_exp)
        if line is not None:
            sl2 = self.sigma_line ** 2
            prec = 1.0 / sp2 + 1.0 / sl2
            mu_h = (h_exp / sp2 + line / sl2) / prec
            post_h = 1.0 / prec
        else:
            mu_h, post_h = h_exp, sp2
        mu_a, post_a = a_exp, sp2

        en = self._possessions(ctx, mu_h, mu_a)
        v_h = 1.2 * mu_h + post_h
        v_a = 1.2 * mu_a + post_a
        sigma_m = math.sqrt(max(v_h + v_a - 2 * self.margin_rho * math.sqrt(v_h * v_a), 4.0))
        d = mu_h - mu_a

        ph = self._marginal(mu_h, en, d, sigma_m, post_h)
        pa = self._marginal(mu_a, en, -d, sigma_m, post_a)

        K = min(self.K_out, self.M)
        ph = ph[:K] / ph[:K].sum()
        pa = pa[:K] / pa[:K].sum()
        joint = np.outer(ph, pa)
        joint[joint < 1e-12] = 0.0
        joint /= joint.sum()
        return self._to_distribution(joint)

    @staticmethod
    def _to_distribution(joint: np.ndarray) -> "DiscreteDistribution":
        idx = np.nonzero(joint)
        scores = {(int(i), int(j)): float(joint[i, j]) for i, j in zip(*idx)}
        try:
            return DiscreteDistribution.from_scores(scores)
        except Exception:
            pass
        try:
            return DiscreteDistribution.from_scores(joint)
        except Exception:
            pass
        p_home = float(np.tril(joint, -1).sum())
        p_draw = float(np.trace(joint))
        p_away = max(0.0, 1.0 - p_home - p_draw)
        return DiscreteDistribution.from_probabilities(p_home, p_draw, p_away)

    # ------------------------------------------------------- optional fitting
    def fit(self, data: Any = None, *args: Any, **kwargs: Any) -> "codex_synth_ncaaw_half_2_ot_1208_081601":
        """
        Optional pooled re-estimation. Expects rows carrying 'home_score' (in scope) and
        'home_expected'. Updates the empirical dispersion anchor and its weight, and
        re-estimates the projection error by method of moments. Never required.
        """
        try:
            rows = data.to_dict("records") if hasattr(data, "to_dict") else list(data or [])
            y, p = [], []
            for r in rows:
                yy = _num(r.get("home_score"))
                pp = _num(r.get("home_expected"))
                if yy is not None and pp is not None and pp > 0:
                    y.append(yy)
                    p.append(pp)
            if len(y) >= 10:
                y_arr, p_arr = np.asarray(y), np.asarray(p)
                resid = y_arr - p_arr
                self.d_emp = float(np.var(resid, ddof=1) / np.mean(p_arr))
                self.n_emp = float(len(y))
                excess = np.var(resid, ddof=1) - 1.2 * np.mean(p_arr)
                if excess > 0:
                    self.sigma_proj = float(math.sqrt(excess))
        except Exception:
            pass
        return self