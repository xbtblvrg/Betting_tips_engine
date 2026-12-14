from typing import Any, Dict, Mapping, Optional

import math
import numpy as np
from scipy.optimize import brentq, least_squares
from scipy.special import gammaln, logsumexp

from betting_engine.sandbox_models.base import BaseCandidateModel, DiscreteDistribution, build_universal_score_lattice


class codex_synth_nfl_quarter_4_1214_190228(BaseCandidateModel):
    """
    Deterministic, market-independent NFL fourth-quarter totals candidate.

    The supplied scoring moments initialize a finite-lattice maximum-entropy
    distribution. A conditional allocation then produces a joint score matrix
    while preserving the total distribution and expected home/away scores.

    Why not the proposed compound-binomial model?
        For iid nonnegative possession marks X and N ~ Binomial(n, p),

            Var(sum(X_i)) / E[sum(X_i)]
                = E[X**2] / E[X] - p * E[X].

        Consequently, possession underdispersion alone does not establish
        scoring underdispersion. Possession counts and scoring-mark probabilities
        are not identifiable from the supplied aggregate statistics.

    Calibration:
        E[T]       = home_expected + away_expected
        Var(T)     = baseline_variance * exposure
        cumulant_3 = baseline_cumulant_3 * exposure

    These exposure rules preserve the observed variance/mean ratio and allow
    standardized skewness to decrease as exposure increases.

    No bookmaker prices, lines, or historical side residuals enter the forecast.
    Aggregate wager residuals cannot identify a coherent score-distribution
    correction without the underlying games, lines, and forecasts.

    Optional coefficients must be estimated using training games only. Their
    default value is zero because effects of rest, weather, and game state
    cannot be estimated from the supplied aggregate evidence.

    This is an executable candidate, not a claim of demonstrated holdout skill,
    guaranteed wager acceptance, or benchmarked execution time.
    """

    BASELINE_HOME = 6.12
    BASELINE_AWAY = 5.38
    DISPERSION = 0.733
    SKEWNESS = 0.142

    # Numerical accuracy settings; these are not forecast probability clamps.
    SOLVER_TOLERANCE = math.sqrt(np.finfo(float).eps)
    MOMENT_TOLERANCE = np.cbrt(np.finfo(float).eps)
    MAX_SOLVER_EVALUATIONS = 128

    def __init__(
        self,
        model_id: str = "codex_synth_nfl_quarter_4_1214_190228",
        version: str = "1.0.0",
        league: str = "NFL",
        scope: str = "quarter_4",
        family: str = "totals",
        coefficients: Optional[Mapping[str, float]] = None,
    ):
        super().__init__(
            model_id=model_id,
            version=version,
            league=league,
            scope=scope,
            family=family,
        )
        self.coefficients = {
            str(key): self._finite(value, 0.0)
            for key, value in (coefficients or {}).items()
        }

    @staticmethod
    def _finite(value: Any, default: float) -> float:
        try:
            result = float(value)
        except (TypeError, ValueError, OverflowError):
            return float(default)
        return result if math.isfinite(result) else float(default)

    @classmethod
    def _nonnegative(cls, value: Any, default: float) -> float:
        result = cls._finite(value, default)
        return result if result >= 0.0 else float(default)

    @classmethod
    def _positive(cls, value: Any, default: float) -> float:
        result = cls._finite(value, default)
        return result if result > 0.0 else float(default)

    @staticmethod
    def _mapping(value: Any) -> Mapping[str, Any]:
        return value if isinstance(value, Mapping) else {}

    def _coefficient(self, name: str) -> float:
        return self.coefficients.get(name, 0.0)

    def _expected_scores(self, context: Mapping[str, Any]):
        """
        Input conventions:
          * home_expected/away_expected are Q4 point expectations.
          * Explicit expectations already include attack and defense effects.
          * Without explicit expectations, nested attack/defense are positive
            relative-strength ratios; larger defense means stronger suppression.
          * pace_multiplier is dimensionless.
          * seconds_remaining means seconds remaining within Q4.
          * score_margin is the actual home-minus-away game score margin.
          * Unfitted optional-feature coefficients have a neutral effect.
        """
        home = self._mapping(context.get("home", {}))
        away = self._mapping(context.get("away", {}))
        weather = self._mapping(context.get("weather", {}))

        baseline_home = self._positive(
            context.get("baseline_home"), self.BASELINE_HOME
        )
        baseline_away = self._positive(
            context.get("baseline_away"), self.BASELINE_AWAY
        )

        fallback_home = (
            baseline_home
            * self._positive(home.get("attack"), 1.0)
            / self._positive(away.get("defense"), 1.0)
        )
        fallback_away = (
            baseline_away
            * self._positive(away.get("attack"), 1.0)
            / self._positive(home.get("defense"), 1.0)
        )

        expected_home = self._nonnegative(
            context.get("home_expected"), fallback_home
        )
        expected_away = self._nonnegative(
            context.get("away_expected"), fallback_away
        )

        quarter_seconds = 15.0 * 60.0
        remaining = self._nonnegative(
            context.get("seconds_remaining"), quarter_seconds
        )
        if remaining > quarter_seconds:
            remaining = quarter_seconds

        pace = self._positive(context.get("pace_multiplier"), 1.0)
        exposure = remaining / quarter_seconds * pace

        rest_home = self._nonnegative(context.get("home_rest_days"), 7.0)
        rest_away = self._nonnegative(context.get("away_rest_days"), 7.0)
        rest_difference = math.log1p(rest_home) - math.log1p(rest_away)

        margin = self._finite(context.get("score_margin"), 0.0)
        urgency = math.asinh(margin / 8.0) * (
            1.0 - remaining / quarter_seconds
        )

        wind = self._nonnegative(
            context.get("wind_speed", weather.get("wind_speed")), 0.0
        )
        dome = context.get("is_dome", weather.get("is_dome", False)) is True
        wind_feature = 0.0 if dome else math.log1p(wind)

        common_effect = (
            self._coefficient("wind") * wind_feature
            + self._coefficient("clock_control") * abs(urgency)
        )
        relative_effect = (
            self._coefficient("rest_difference") * rest_difference
            + self._coefficient("score_margin_urgency") * urgency
        )

        try:
            home_scale = math.exp(common_effect + relative_effect)
            away_scale = math.exp(common_effect - relative_effect)
        except OverflowError as error:
            raise ArithmeticError(
                "Configured feature coefficients overflow expected scores."
            ) from error

        expected_home *= exposure * home_scale
        expected_away *= exposure * away_scale

        if not math.isfinite(expected_home + expected_away):
            raise ArithmeticError("Expected scores must remain finite.")

        return expected_home, expected_away

    @staticmethod
    def _lattice_moments(total: float):
        """
        Moment continuation near zero.

        NFL score 1 is unattainable. Therefore the minimum variance for a
        nonnegative integer total with mean m in [0, 2] is m*(2-m).

        When the supplied dispersion is below this feasibility boundary, use
        the unique adjacent-lattice distribution. This is a mathematical
        feasibility correction, not an arbitrary variance floor.
        """
        lower = math.floor(total)
        upper = lower + 1

        if lower == 1:
            lower = 0
        if upper == 1:
            upper = 2

        fraction = (total - lower) / (upper - lower)
        variance = (total - lower) * (upper - total)
        return lower, upper, fraction, variance

    def _total_distribution(self, mean: float) -> np.ndarray:
        if mean == 0.0:
            return np.ones(1, dtype=float)

        baseline_mean = self.BASELINE_HOME + self.BASELINE_AWAY
        baseline_variance = self.DISPERSION * baseline_mean
        exposure = mean / baseline_mean

        variance = baseline_variance * exposure
        third_central = (
            self.SKEWNESS * baseline_variance ** 1.5 * exposure
        )

        lower, upper, fraction, minimum_variance = self._lattice_moments(mean)
        if variance <= minimum_variance:
            probabilities = np.zeros(upper + 1, dtype=float)
            probabilities[lower] = 1.0 - fraction
            probabilities[upper] = fraction
            return probabilities

        standard_deviation = math.sqrt(variance)
        skewness = third_central / standard_deviation ** 3

        # Machine-precision-derived initial support, followed by expansion
        # whenever the requested moments or boundary mass require it.
        numerical_radius = math.sqrt(-2.0 * math.log(np.finfo(float).eps))
        maximum = math.ceil(
            mean + standard_deviation * (numerical_radius + abs(skewness))
        )
        maximum = max(maximum, upper)

        for _ in range(4):
            support = np.arange(maximum + 1, dtype=float)
            support = support[support != 1.0]
            z = (support - mean) / standard_deviation
            features = np.column_stack((z, z * z, z * z * z))
            target = np.array((0.0, 1.0, skewness), dtype=float)

            # Rescaling preserves the constraints and improves conditioning
            # when the support is asymmetric.
            feature_scale = np.maximum(
                np.sqrt(np.mean(features * features, axis=0)),
                np.ones(3, dtype=float),
            )
            features = features / feature_scale
            target = target / feature_scale

            # This quadratic reference is in the constrained feature span.
            # It changes parameterization, not the maximum-entropy solution.
            log_reference = -0.5 * z * z

            def probabilities_for(parameters):
                logits = log_reference + features @ parameters
                return np.exp(logits - logsumexp(logits))

            def residual(parameters):
                probabilities = probabilities_for(parameters)
                return probabilities @ features - target

            def jacobian(parameters):
                probabilities = probabilities_for(parameters)
                expectation = probabilities @ features
                centered = features - expectation
                return centered.T @ (probabilities[:, None] * centered)

            solution = least_squares(
                residual,
                np.zeros(3, dtype=float),
                jac=jacobian,
                ftol=self.SOLVER_TOLERANCE,
                xtol=self.SOLVER_TOLERANCE,
                gtol=np.finfo(float).eps,
                max_nfev=self.MAX_SOLVER_EVALUATIONS,
            )
            probabilities = probabilities_for(solution.x)
            raw_residual = residual(solution.x) * feature_scale

            moments_match = (
                np.max(np.abs(raw_residual)) <= self.MOMENT_TOLERANCE
            )
            boundary_is_negligible = (
                probabilities[-1] <= self.SOLVER_TOLERANCE
            )

            if moments_match and boundary_is_negligible:
                result = np.zeros(maximum + 1, dtype=float)
                result[support.astype(int)] = probabilities
                return result / result.sum()

            maximum *= 2

        # Never silently replace the requested moments with an unrelated
        # Poisson distribution or return an unconverged score forecast.
        raise ArithmeticError(
            "Requested scoring moments could not be represented accurately."
        )

    def _joint_scores(
        self,
        total_probabilities: np.ndarray,
        expected_home: float,
        expected_away: float,
    ) -> np.ndarray:
        """
        Allocate total points with a conditional binomial reference.

        Both team scores exclude 1. A single fitted exponential tilt matches
        the requested home expectation exactly; every row retains its original
        total probability. Rows here index totals, columns index home scores.
        """
        size = len(total_probabilities)
        totals = np.arange(size, dtype=float)[:, None]
        home = np.arange(size, dtype=float)[None, :]
        away = totals - home

        valid = (away >= 0.0) & (home != 1.0) & (away != 1.0)
        log_weights = np.full((size, size), -np.inf, dtype=float)

        total_grid = np.broadcast_to(totals, (size, size))
        home_grid = np.broadcast_to(home, (size, size))
        log_weights[valid] = (
            gammaln(total_grid[valid] + 1.0)
            - gammaln(home_grid[valid] + 1.0)
            - gammaln(away[valid] + 1.0)
        )

        active = total_probabilities > 0.0
        active_weights = log_weights[active]
        active_probabilities = total_probabilities[active]
        active_totals = np.arange(size, dtype=int)[active]
        home_values = np.arange(size, dtype=float)

        def conditional(tilt):
            logits = active_weights + tilt * home_values[None, :]
            return np.exp(logits - logsumexp(logits, axis=1)[:, None])

        if expected_home == 0.0:
            allocation = np.zeros_like(active_weights)
            allocation[:, 0] = 1.0
        elif expected_away == 0.0:
            allocation = np.zeros_like(active_weights)
            allocation[np.arange(len(active_totals)), active_totals] = 1.0
        else:
            def mean_residual(tilt):
                allocation_at_tilt = conditional(tilt)
                return float(
                    active_probabilities
                    @ (allocation_at_tilt @ home_values)
                    - expected_home
                )

            center = math.log(expected_home / expected_away)
            width = 1.0
            left, right = center - width, center + width

            while mean_residual(left) > 0.0 or mean_residual(right) < 0.0:
                width *= 2.0
                left, right = center - width, center + width

            tilt = brentq(
                mean_residual,
                left,
                right,
                xtol=self.SOLVER_TOLERANCE,
            )
            allocation = conditional(tilt)

        mass = active_probabilities[:, None] * allocation
        total_indices = active_totals[:, None]
        home_indices = np.broadcast_to(
            np.arange(size, dtype=int)[None, :], mass.shape
        )
        away_indices = total_indices - home_indices
        reachable = away_indices >= 0

        scores = np.zeros((size, size), dtype=float)
        scores[
            home_indices[reachable],
            away_indices[reachable],
        ] = mass[reachable]

        normalization = float(scores.sum())
        if (
            not math.isfinite(normalization)
            or normalization <= 0.0
            or not np.all(np.isfinite(scores))
            or np.any(scores < 0.0)
        ):
            raise ArithmeticError("Invalid joint score probability matrix.")

        return scores / normalization

    def predict_distribution(
        self, game_context: Dict[str, Any]
    ) -> DiscreteDistribution:
        context = self._mapping(game_context)
        expected_home, expected_away = self._expected_scores(context)
        total_probabilities = self._total_distribution(
            expected_home + expected_away
        )
        scores = self._joint_scores(
            total_probabilities,
            expected_home,
            expected_away,
        )
        return DiscreteDistribution.from_scores(scores)