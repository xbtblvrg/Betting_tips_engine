from typing import Any, Dict, Mapping, Optional
import math

import numpy as np
from scipy.optimize import least_squares
from scipy.special import logsumexp

from betting_engine.sandbox_models.base import BaseCandidateModel, DiscreteDistribution, build_universal_score_lattice


class codex_synth_ncaaf_half_2_ot_1215_222014(BaseCandidateModel):
    """
    Deterministic, market-independent candidate for NCAAF second-half home totals.

    The default home marginal matches the supplied mean, variance/mean and
    skewness using a discrete maximum-entropy moment projection. The supplied
    moments describe the entire half_2_ot scope; overtime is therefore already
    included rather than added a second time.

    Important identification limits:
      * Aggregate wager residuals do not identify a scoring-distribution shift.
      * Drive probabilities, halftime effects, overtime dependence and 3/7-point
        clustering cannot be estimated from the supplied aggregate statistics.
      * The away marginal borrows home dispersion/skewness as an explicit prior.
      * Out-of-sample calibration, positive Brier skill and runtime must be
        measured in the actual evaluation environment; they are not guaranteed.

    Optional constructor parameters support independently estimated state
    coefficients and score-specific log weights. Defaults require no fitting.

    Context conventions:
      * home_expected / away_expected are expectations for this exact scope,
        including overtime. When supplied, they supersede situational scaling.
      * Otherwise, baseline expectations are multiplied by pace_factor and
        normalized offensive/defensive ratings. Ratings default to one.
      * A larger defense rating means stronger defense.
      * pace_factor is a dimensionless ratio, not raw plays per game.
      * State coefficients are log-mean effects per indicated feature unit.
      * home_score_log_weights / away_score_log_weights are constructor inputs,
        not bookmaker probabilities.

    No odds, betting lines or market probabilities enter the forecast.
    evaluate_market is inherited unchanged.
    """

    EMPIRICAL_HOME_MEAN = 14.00
    EMPIRICAL_AWAY_MEAN = 12.50
    EMPIRICAL_DISPERSION = 0.272
    EMPIRICAL_SKEWNESS = -0.075

    _EPS = np.finfo(np.float64).eps
    _MOMENT_TOLERANCE = math.sqrt(_EPS)

    def __init__(
        self,
        model_id: str = "codex_synth_ncaaf_half_2_ot_1215_222014",
        version: str = "1.0.0",
        league: str = "NCAAF",
        scope: str = "half_2_ot",
        family: str = "home_total",
        state_coefficients: Optional[Mapping[str, float]] = None,
        home_score_log_weights: Optional[Mapping[int, float]] = None,
        away_score_log_weights: Optional[Mapping[int, float]] = None,
    ):
        super().__init__(
            model_id=model_id,
            version=version,
            league=league,
            scope=scope,
            family=family,
        )
        self._coefficients = self._clean_coefficients(state_coefficients)
        self._home_log_weights = self._clean_score_weights(
            home_score_log_weights
        )
        self._away_log_weights = self._clean_score_weights(
            away_score_log_weights
        )

        # Precompute the ready-to-evaluate empirical fallback distributions.
        # These arrays are immutable; prediction does not mutate model state.
        self._default_home = self._marginal(
            self.EMPIRICAL_HOME_MEAN,
            self.EMPIRICAL_DISPERSION,
            self.EMPIRICAL_SKEWNESS,
            self._home_log_weights,
        )
        self._default_away = self._marginal(
            self.EMPIRICAL_AWAY_MEAN,
            self.EMPIRICAL_DISPERSION,
            self.EMPIRICAL_SKEWNESS,
            self._away_log_weights,
        )
        self._default_home.setflags(write=False)
        self._default_away.setflags(write=False)

    @staticmethod
    def _number(value: Any, default: float) -> float:
        if value is None or isinstance(value, (bool, np.bool_)):
            return default
        try:
            result = float(value)
        except (TypeError, ValueError, OverflowError):
            return default
        return result if math.isfinite(result) else default

    @classmethod
    def _positive(cls, value: Any, default: float) -> float:
        result = cls._number(value, default)
        return result if result > 0.0 else default

    @classmethod
    def _clean_coefficients(
        cls, values: Optional[Mapping[str, float]]
    ) -> Dict[str, float]:
        source = values if isinstance(values, Mapping) else {}
        names = (
            "halftime_margin",
            "rest_difference",
            "wind_speed",
            "temperature_difference",
        )
        return {
            name: cls._number(source.get(name), 0.0)
            for name in names
        }

    @classmethod
    def _clean_score_weights(
        cls, values: Optional[Mapping[int, float]]
    ) -> Dict[int, float]:
        if not isinstance(values, Mapping):
            return {}

        result = {}
        for score, weight in values.items():
            numeric_score = cls._number(score, float("nan"))
            numeric_weight = cls._number(weight, float("nan"))
            if (
                math.isfinite(numeric_score)
                and numeric_score >= 0.0
                and numeric_score.is_integer()
                and math.isfinite(numeric_weight)
            ):
                result[int(numeric_score)] = numeric_weight
        return result

    @staticmethod
    def _mapping(value: Any) -> Mapping[str, Any]:
        return value if isinstance(value, Mapping) else {}

    def _expected(
        self, context: Mapping[str, Any], side: str
    ) -> float:
        other = "away" if side == "home" else "home"
        empirical = (
            self.EMPIRICAL_HOME_MEAN
            if side == "home"
            else self.EMPIRICAL_AWAY_MEAN
        )

        supplied = self._number(
            context.get(side + "_expected"), float("nan")
        )
        if math.isfinite(supplied) and supplied >= 0.0:
            return supplied

        baseline = self._positive(
            context.get("baseline_" + side), empirical
        )
        own = self._mapping(context.get(side))
        opponent = self._mapping(context.get(other))
        weather = self._mapping(context.get("weather"))

        attack = self._positive(own.get("attack"), 1.0)
        defense = self._positive(opponent.get("defense"), 1.0)
        pace = self._positive(context.get("pace_factor"), 1.0)

        home_rest = self._number(
            context.get("home_rest_days"), float("nan")
        )
        away_rest = self._number(
            context.get("away_rest_days"), float("nan")
        )
        rest_difference = (
            home_rest - away_rest
            if math.isfinite(home_rest) and math.isfinite(away_rest)
            else 0.0
        )
        margin = self._number(context.get("halftime_margin"), 0.0)

        dome_value = context.get("is_dome", weather.get("is_dome"))
        is_dome = (
            dome_value is True
            or (
                isinstance(dome_value, str)
                and dome_value.lower() in ("true", "yes", "1")
            )
        )
        wind = (
            0.0
            if is_dome
            else self._number(
                context.get("wind_speed", weather.get("wind_speed")), 0.0
            )
        )

        # Temperature effects require an explicit reference temperature in
        # matching units. Missing temperature information has zero effect.
        temperature = self._number(
            context.get("temp", weather.get("temp")), float("nan")
        )
        reference_temperature = self._number(
            context.get("reference_temperature"), float("nan")
        )
        temperature_difference = (
            temperature - reference_temperature
            if math.isfinite(temperature)
            and math.isfinite(reference_temperature)
            else 0.0
        )

        direction = 1.0 if side == "home" else -1.0
        coefficients = self._coefficients
        log_mean = (
            math.log(baseline)
            + math.log(attack)
            - math.log(defense)
            + math.log(pace)
            + coefficients["halftime_margin"] * direction * margin
            + coefficients["rest_difference"] * direction * rest_difference
            + coefficients["wind_speed"] * wind
            + coefficients["temperature_difference"] * temperature_difference
        )

        try:
            result = math.exp(log_mean)
        except OverflowError:
            return empirical
        return result if math.isfinite(result) and result > 0.0 else empirical

    @classmethod
    def _marginal(
        cls,
        mean: float,
        dispersion: float,
        skewness: float,
        score_log_weights: Mapping[int, float],
    ) -> np.ndarray:
        """
        Minimize KL(p || q) subject to three score-moment constraints.

        With x=(score-mean)/sd:
            p(score) ∝ q(score) exp(theta1*x + theta2*x² + theta3*x³)
            E[x]=0, E[x²]=1, E[x³]=skewness.

        q is uniform unless independently estimated lattice weights are supplied.
        All nonnegative integer scores are retained, including rare one-point
        outcomes. No unsupported touchdown/field-goal frequency is invented.

        The finite support is a numerical approximation, not a physical maximum.
        Its initial width is derived from floating-point resolution. Failed
        moment feasibility triggers support expansion, not probability clipping.
        """
        if mean == 0.0:
            return np.array([1.0], dtype=np.float64)

        variance = mean * dispersion
        if not math.isfinite(variance) or variance <= 0.0:
            raise ArithmeticError("Invalid scoring variance.")

        # Any integer-valued variable has this minimum possible variance.
        fraction = mean - math.floor(mean)
        minimum_variance = fraction * (1.0 - fraction)
        if variance <= minimum_variance:
            raise ArithmeticError("Requested discrete moments are infeasible.")

        sd = math.sqrt(variance)
        width = math.sqrt(-2.0 * math.log(cls._EPS))
        upper = max(
            math.ceil(mean + width * sd),
            max(score_log_weights, default=0),
        )

        # A computational budget, not an odds, probability or valuation clamp.
        # Exceeding it rejects malformed/extreme inputs to the empirical fallback.
        maximum_score = np.iinfo(np.uint8).max
        if upper > maximum_score:
            raise ArithmeticError("Score support exceeds computation budget.")

        target = np.array([0.0, 1.0, skewness], dtype=np.float64)

        while upper <= maximum_score:
            scores = np.arange(upper + 1, dtype=np.float64)
            x = (scores - mean) / sd
            statistics = np.column_stack((x, x * x, x * x * x))
            log_reference = np.array(
                [
                    score_log_weights.get(score, 0.0)
                    for score in range(upper + 1)
                ],
                dtype=np.float64,
            )

            def probabilities(theta: np.ndarray) -> np.ndarray:
                log_mass = log_reference + statistics @ theta
                return np.exp(log_mass - logsumexp(log_mass))

            def residual(theta: np.ndarray) -> np.ndarray:
                mass = probabilities(theta)
                return mass @ statistics - target

            def jacobian(theta: np.ndarray) -> np.ndarray:
                mass = probabilities(theta)
                expectation = mass @ statistics
                centered = statistics - expectation
                return centered.T @ (mass[:, None] * centered)

            # The quadratic coefficient follows from exp(-x²/2), used only
            # as a numerical starting point for the constrained solution.
            solution = least_squares(
                residual,
                np.array([0.0, -0.5, 0.0], dtype=np.float64),
                jac=jacobian,
                ftol=cls._MOMENT_TOLERANCE,
                xtol=cls._MOMENT_TOLERANCE,
                gtol=cls._MOMENT_TOLERANCE,
                max_nfev=np.iinfo(np.uint8).max,
            )
            mass = probabilities(solution.x)
            error = np.max(np.abs(mass @ statistics - target))

            if (
                math.isfinite(float(error))
                and error <= cls._MOMENT_TOLERANCE
                and np.all(np.isfinite(mass))
                and np.all(mass >= 0.0)
            ):
                mass /= mass.sum(dtype=np.float64)
                return mass

            # Geometric numerical support expansion; forecast probabilities
            # remain unconstrained except by normalization and the moments.
            upper = (upper + 1) * 2 - 1

        raise ArithmeticError("Moment projection failed within compute budget.")

    def _predict_marginal(
        self, context: Mapping[str, Any], side: str
    ) -> np.ndarray:
        is_home = side == "home"
        default = self._default_home if is_home else self._default_away
        empirical_mean = (
            self.EMPIRICAL_HOME_MEAN
            if is_home
            else self.EMPIRICAL_AWAY_MEAN
        )
        weights = (
            self._home_log_weights if is_home else self._away_log_weights
        )
        mean = self._expected(context, side)
        dispersion = self._positive(
            context.get(side + "_dispersion_index"),
            self.EMPIRICAL_DISPERSION,
        )

        # Constant dispersion and inverse-square-root skew scaling correspond
        # to additive exposure scaling of the first three cumulants.
        default_skewness = (
            self.EMPIRICAL_SKEWNESS * math.sqrt(empirical_mean / mean)
            if mean > 0.0
            else 0.0
        )
        skewness = self._number(
            context.get(side + "_skewness"), default_skewness
        )

        if (
            mean == empirical_mean
            and dispersion == self.EMPIRICAL_DISPERSION
            and skewness == self.EMPIRICAL_SKEWNESS
        ):
            return default

        try:
            return self._marginal(mean, dispersion, skewness, weights)
        except (ArithmeticError, FloatingPointError, ValueError, OverflowError):
            # Invalid optional inputs never invalidate the distribution.
            # This fallback deliberately uses the documented empirical prior.
            return default

    def predict_distribution(
        self, game_context: Dict[str, Any]
    ) -> DiscreteDistribution:
        context = self._mapping(game_context)
        home = self._predict_marginal(context, "home")
        away = self._predict_marginal(context, "away")

        # A home-total contract depends only on the home marginal. Independent
        # coupling is the maximum-entropy completion when joint information
        # is unavailable; this candidate is not intended for spread pricing.
        size = max(home.size, away.size)
        home_padded = np.zeros(size, dtype=np.float64)
        away_padded = np.zeros(size, dtype=np.float64)
        home_padded[:home.size] = home
        away_padded[:away.size] = away

        scores = np.multiply.outer(home_padded, away_padded)
        scores /= scores.sum(dtype=np.float64)

        # Integer-line pushes remain explicit diagonal/row score mass.
        # Settlement and conditional win probabilities belong to the inherited
        # market evaluator rather than an over/under-specific probability shift.
        return DiscreteDistribution.from_scores(scores)