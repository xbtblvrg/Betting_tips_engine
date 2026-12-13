from typing import Any, Dict, Mapping, Optional
import math

import numpy as np
from scipy.special import gammainc, gammaincc, ndtr
from scipy.stats import gamma, norm, poisson

from betting_engine.sandbox_models.base import BaseCandidateModel, DiscreteDistribution, build_universal_score_lattice


class codex_synth_ncaam_half_2_ot_1213_141622(BaseCandidateModel):
    """
    Independent second-half-plus-OT integer-score model.

    Construction
    ------------
    Let M be the home-minus-away segment margin. A centered, reflected
    gamma variable matches its specified mean, variance and third
    standardized cumulant:

        a = 4 / skew**2
        b = sqrt(variance / a)
        M = mean + sign(skew) * b * (G - a),  G ~ Gamma(a, 1).

    The zero-skew limit is Gaussian. Integrating over integer-width bins
    produces an integer margin distribution. Rounding introduces a small
    discretization difference from the continuous target moments.

    Given integer margin D and independent paired scoring K:

        home_score = K + max(D, 0)
        away_score = K + max(-D, 0).

    This preserves the entire margin PMF, so opposite spread contracts
    derive from one coherent score matrix, including pushes.

    Identification limitations
    --------------------------
    The supplied dispersion ratio has no stated denominator. The default
    explicitly interprets it as Var(margin) / abs(E[margin]), giving
    35.630 * abs(37.25 - 35.25) = 71.26. Supply `margin_variance` or a
    correctly defined `baseline_margin_variance` when available.

    The empirical moments already describe the OT-inclusive segment.
    This implementation does not add a second, unidentified OT component.
    Regulation OT eligibility depends on the full-game tie, not a tie in
    the second-half segment alone.

    Selected-wager residuals cannot identify a corrected unconditional
    margin law or establish a causal home-whistle effect. No side-specific
    probability haircut, bookmaker blend, or claimed OOS guarantee is
    imposed. Optional coefficients must be estimated on chronological
    training folds and frozen before validation.

    Computational limits below are allocation safeguards, not probability
    clamps. Inputs demanding larger allocations fall back to the empirical
    baseline. Inference latency must be benchmarked on the target runtime.
    """

    BASE_HOME = 37.25
    BASE_AWAY = 35.25
    DISPERSION = 35.630
    BASE_SKEW = -0.314
    BASE_VARIANCE = DISPERSION * abs(BASE_HOME - BASE_AWAY)

    # Operational allocation budget; does not truncate a computed PMF.
    MAX_SCORE_CELLS = 1_000_000
    TAIL_TOLERANCE = np.finfo(np.float64).eps

    def __init__(
        self,
        model_id: str = "codex_synth_ncaam_half_2_ot_1213_141622",
        version: str = "1.0.0",
        league: str = "NCAAM",
        scope: str = "half_2_ot",
        family: str = "spreads",
        coefficients: Optional[Mapping[str, float]] = None,
    ):
        super().__init__(
            model_id=model_id,
            version=version,
            league=league,
            scope=scope,
            family=family,
        )
        supplied = coefficients if isinstance(coefficients, Mapping) else {}
        self.coefficients = {
            name: self._number(supplied.get(name), 0.0)
            for name in (
                "rest",
                "halftime_pace",
                "close_home_effect",
                "state_log_variance",
            )
        }
        self._baseline_scores = self._score_matrix(
            self.BASE_HOME,
            self.BASE_AWAY,
            self.BASE_VARIANCE,
            self.BASE_SKEW,
        )
        self._baseline_scores.setflags(write=False)

    @staticmethod
    def _number(value: Any, default: float) -> float:
        if value is None or isinstance(value, (bool, np.bool_)):
            return float(default)
        try:
            result = float(value)
        except (TypeError, ValueError, OverflowError):
            return float(default)
        return result if math.isfinite(result) else float(default)

    @classmethod
    def _positive(cls, value: Any, default: float) -> float:
        result = cls._number(value, default)
        return result if result > 0.0 else float(default)

    @classmethod
    def _nonnegative(cls, value: Any, default: float) -> float:
        result = cls._number(value, default)
        return result if result >= 0.0 else float(default)

    @staticmethod
    def _mapping(value: Any) -> Mapping[str, Any]:
        return value if isinstance(value, Mapping) else {}

    def _situational_moments(
        self, context: Mapping[str, Any]
    ) -> tuple[float, float, float, float]:
        baseline_home = self._positive(
            context.get("baseline_home"), self.BASE_HOME
        )
        baseline_away = self._positive(
            context.get("baseline_away"), self.BASE_AWAY
        )
        home = self._mapping(context.get("home"))
        away = self._mapping(context.get("away"))

        # Only dimensionless attack/defense factors are accepted implicitly.
        # Raw ratings require caller-supplied normalization.
        fallback_home = (
            baseline_home
            * self._positive(home.get("attack_factor"), 1.0)
            * self._positive(away.get("defense_concession_factor"), 1.0)
        )
        fallback_away = (
            baseline_away
            * self._positive(away.get("attack_factor"), 1.0)
            * self._positive(home.get("defense_concession_factor"), 1.0)
        )
        home_mean = self._nonnegative(
            context.get("home_expected"), fallback_home
        )
        away_mean = self._nonnegative(
            context.get("away_expected"), fallback_away
        )

        # Incremental exposure relative to the supplied expected scores.
        # Explicit pace_adjustment takes precedence over a pace/baseline ratio.
        pace = self._positive(
            context.get("pace", context.get("tempo")), 1.0
        )
        baseline_pace = self._positive(
            context.get("baseline_pace", context.get("baseline_tempo")), pace
        )
        exposure = self._positive(
            context.get("pace_adjustment"), pace / baseline_pace
        )

        baseline_variance = self._positive(
            context.get("baseline_margin_variance"), self.BASE_VARIANCE
        )
        halftime_margin = self._number(context.get("halftime_margin"), 0.0)
        state_distance = abs(halftime_margin) / math.sqrt(baseline_variance)

        home_rest = self._nonnegative(context.get("home_rest_days"), 0.0)
        away_rest = self._nonnegative(context.get("away_rest_days"), 0.0)
        rest_difference = math.log1p(home_rest) - math.log1p(away_rest)
        rest_effect = self.coefficients["rest"] * rest_difference

        exposure *= math.exp(
            self.coefficients["halftime_pace"] * math.log1p(state_distance)
        )
        home_mean *= exposure * math.exp(rest_effect / 2.0)
        away_mean *= exposure * math.exp(-rest_effect / 2.0)

        total_mean = home_mean + away_mean
        baseline_total = baseline_home + baseline_away

        # Independent incremental scoring cumulants scale with exposure.
        # Therefore variance scales linearly and standardized skew as t^-1/2.
        scoring_exposure = total_mean / baseline_total
        if scoring_exposure == 0.0:
            return 0.0, 0.0, 0.0, 0.0

        variance = baseline_variance * scoring_exposure
        variance *= math.exp(
            self.coefficients["state_log_variance"]
            * math.log1p(state_distance)
        )
        variance = self._positive(context.get("margin_variance"), variance)

        base_skew = self._number(
            context.get("baseline_margin_skewness"), self.BASE_SKEW
        )
        skew = self._number(
            context.get("margin_skewness"),
            base_skew / math.sqrt(scoring_exposure),
        )

        # Optional learned home advantage acts on scoring intensities, not
        # on which side is being quoted. Total expected scoring is preserved.
        close_exposure = math.exp(-state_distance)
        home_effect = self.coefficients["close_home_effect"] * close_exposure
        if home_mean > 0.0 and away_mean > 0.0 and home_effect != 0.0:
            adjusted_home = home_mean * math.exp(home_effect / 2.0)
            adjusted_away = away_mean * math.exp(-home_effect / 2.0)
            denominator = adjusted_home + adjusted_away
            home_mean = total_mean * adjusted_home / denominator
            away_mean = total_mean * adjusted_away / denominator

        return home_mean, away_mean, variance, skew

    @classmethod
    def _integer_margin(
        cls, mean: float, variance: float, skew: float
    ) -> tuple[np.ndarray, np.ndarray]:
        sd = math.sqrt(variance)
        tolerance = cls.TAIL_TOLERANCE

        # Below floating-point resolution use the analytic Gaussian limit.
        gaussian_limit = abs(skew) <= math.sqrt(tolerance)
        if gaussian_limit:
            lower = mean + sd * norm.ppf(tolerance)
            upper = mean + sd * norm.isf(tolerance)
            shape = scale = endpoint = 0.0
        else:
            shape = 4.0 / (skew * skew)
            scale = sd / math.sqrt(shape)
            low_gamma = gamma.ppf(tolerance, shape)
            high_gamma = gamma.isf(tolerance, shape)
            if skew < 0.0:
                endpoint = mean + shape * scale
                lower = endpoint - scale * high_gamma
                upper = endpoint - scale * low_gamma
            else:
                endpoint = mean - shape * scale
                lower = endpoint + scale * low_gamma
                upper = endpoint + scale * high_gamma

        if not (math.isfinite(lower) and math.isfinite(upper)):
            raise ArithmeticError("Nonfinite margin support")

        first = math.floor(lower)
        last = math.ceil(upper)
        maximum_dimension = math.isqrt(cls.MAX_SCORE_CELLS)
        if max(abs(first), abs(last)) + 1 > maximum_dimension:
            raise ArithmeticError("Margin support exceeds allocation budget")

        margins = np.arange(first, last + 1, dtype=np.int64)
        left = margins.astype(np.float64) - 0.5
        right = left + 1.0

        if gaussian_limit:
            z_left = (left - mean) / sd
            z_right = (right - mean) / sd
            cdf_difference = ndtr(z_right) - ndtr(z_left)
            survival_difference = ndtr(-z_left) - ndtr(-z_right)
            probabilities = np.where(
                left >= mean, survival_difference, cdf_difference
            )
        else:
            if skew < 0.0:
                gamma_left = np.maximum((endpoint - right) / scale, 0.0)
                gamma_right = np.maximum((endpoint - left) / scale, 0.0)
            else:
                gamma_left = np.maximum((left - endpoint) / scale, 0.0)
                gamma_right = np.maximum((right - endpoint) / scale, 0.0)

            lower_cdf = gammainc(shape, gamma_left)
            upper_cdf = gammainc(shape, gamma_right)
            lower_survival = gammaincc(shape, gamma_left)
            upper_survival = gammaincc(shape, gamma_right)
            probabilities = np.where(
                lower_cdf > 0.5,
                lower_survival - upper_survival,
                upper_cdf - lower_cdf,
            )

        probabilities = cls._normalize(probabilities)
        return margins, probabilities

    @staticmethod
    def _normalize(probabilities: np.ndarray) -> np.ndarray:
        probabilities = np.asarray(probabilities, dtype=np.float64)
        if not np.all(np.isfinite(probabilities)):
            raise ArithmeticError("Nonfinite probability mass")
        if np.any(probabilities < 0.0):
            raise ArithmeticError("Negative probability mass")
        mass = float(np.sum(probabilities, dtype=np.float64))
        if mass <= 0.0 or not math.isfinite(mass):
            raise ArithmeticError("Invalid total probability mass")
        return probabilities / mass

    @classmethod
    def _score_matrix(
        cls,
        home_mean: float,
        away_mean: float,
        variance: float,
        skew: float,
    ) -> np.ndarray:
        if not all(
            math.isfinite(value)
            for value in (home_mean, away_mean, variance, skew)
        ):
            raise ArithmeticError("Nonfinite moments")
        if home_mean < 0.0 or away_mean < 0.0 or variance < 0.0:
            raise ArithmeticError("Invalid moments")

        total_mean = home_mean + away_mean
        if total_mean == 0.0:
            if variance != 0.0:
                raise ArithmeticError("Positive variance with zero scoring")
            return np.ones((1, 1), dtype=np.float64)
        if variance == 0.0:
            raise ArithmeticError("Degenerate nonzero-scoring specification")

        margins, margin_probabilities = cls._integer_margin(
            home_mean - away_mean, variance, skew
        )
        expected_absolute_margin = float(
            np.dot(np.abs(margins), margin_probabilities)
        )

        # Necessary nonnegative-score feasibility condition, not a clamp.
        if expected_absolute_margin > total_mean:
            raise ArithmeticError("Margin law incompatible with expected total")

        paired_mean = (total_mean - expected_absolute_margin) / 2.0
        if paired_mean == 0.0:
            pair_counts = np.zeros(1, dtype=np.int64)
            pair_probabilities = np.ones(1, dtype=np.float64)
        else:
            upper_pair = float(poisson.isf(cls.TAIL_TOLERANCE, paired_mean))
            if not math.isfinite(upper_pair):
                raise ArithmeticError("Nonfinite paired-score support")
            pair_limit = math.ceil(upper_pair)
            dimension = pair_limit + int(np.max(np.abs(margins))) + 1
            if dimension * dimension > cls.MAX_SCORE_CELLS:
                raise ArithmeticError("Score matrix exceeds allocation budget")
            pair_counts = np.arange(pair_limit + 1, dtype=np.int64)
            pair_probabilities = cls._normalize(
                poisson.pmf(pair_counts, paired_mean)
            )

        home_offsets = np.maximum(margins, 0)
        away_offsets = np.maximum(-margins, 0)
        dimension = (
            int(pair_counts[-1])
            + int(max(np.max(home_offsets), np.max(away_offsets)))
            + 1
        )
        if dimension * dimension > cls.MAX_SCORE_CELLS:
            raise ArithmeticError("Score matrix exceeds allocation budget")

        scores = np.zeros((dimension, dimension), dtype=np.float64)
        home_indices = home_offsets[:, None] + pair_counts[None, :]
        away_indices = away_offsets[:, None] + pair_counts[None, :]

        # Each (margin, paired-score count) maps to a unique score pair.
        scores[home_indices, away_indices] = (
            margin_probabilities[:, None] * pair_probabilities[None, :]
        )
        return cls._normalize(scores)

    def predict_distribution(
        self, game_context: Dict[str, Any]
    ) -> DiscreteDistribution:
        context = self._mapping(game_context)
        try:
            moments = self._situational_moments(context)
            scores = self._score_matrix(*moments)
        except (ArithmeticError, ValueError, TypeError):
            # Invalid optional inputs cannot disable immediate inference.
            scores = self._baseline_scores.copy()

        # Rows are home segment scores; columns are away segment scores.
        # Spread lines and prices are intentionally left to the inherited
        # market evaluator, avoiding double application of the handicap.
        return DiscreteDistribution.from_scores(scores)