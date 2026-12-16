from functools import lru_cache
import math
from typing import Any, Dict

import numpy as np
from scipy.optimize import least_squares
from scipy.special import logsumexp

from betting_engine.sandbox_models.base import BaseCandidateModel, DiscreteDistribution, build_universal_score_lattice


class codex_synth_ncaaf_half_1_1216_060230(BaseCandidateModel):
    """
    Independent, moment-constrained first-half home-score candidate.

    The supplied means, dispersion and skewness are initialization evidence,
    not fitted calibration parameters. Aggregate wager residuals cannot
    identify a score-distribution correction, establish closing-market Brier
    superiority, or guarantee profitable out-of-sample betting.

    A maximum-entropy distribution is fitted on the nonnegative integer
    scoring lattice. Integer support preserves pushes and key-number
    thresholds without inventing unidentified possession probabilities.

    The reported dispersion is provisionally interpreted as score
    variance/mean. Verify that interpretation against unselected game-level
    first-half scores before deployment. This model does not assert that
    dispersion is compatible with independent football possessions.

    Inputs:
      home_expected, away_expected:
          Expectations already expressed for the first half.
      home_expected_scope, away_expected_scope:
          Optional scope labels; mismatched expectations are ignored.
      home_exposure_factor, away_exposure_factor:
          Positive multiplicative adjustments, already normalized.
      pace_factor:
          Positive pace multiplier relative to the expectation's baseline.
      home/away.attack_factor, home/away.defense_factor:
          Explicitly normalized factors. Larger defense_factor means stronger
          defense. Unqualified attack/defense ratings are intentionally unused.
      coefficients:
          Optional constructor mapping containing independently estimated
          rest_difference, wind_speed and temperature_delta coefficients.

    Missing, malformed and nonfinite optional values receive neutral defaults.
    Markets, odds, lines and historical side PnL never enter the forecast.
    """

    _EPS = np.finfo(np.float64).eps
    _TOL = math.sqrt(_EPS)

    def __init__(
        self,
        model_id="codex_synth_ncaaf_half_1_1216_060230",
        version="1.0.0",
        league="NCAAF",
        scope="half_1",
        family="home_total",
        coefficients=None,
    ):
        super().__init__(
            model_id=model_id,
            version=version,
            league=league,
            scope=scope,
            family=family,
        )
        self._coefficients = dict(
            coefficients if isinstance(coefficients, dict) else {}
        )

    @staticmethod
    def _number(value, default):
        if isinstance(value, (bool, np.bool_)):
            return float(default)
        try:
            result = float(value)
        except (TypeError, ValueError, OverflowError):
            return float(default)
        return result if math.isfinite(result) else float(default)

    @classmethod
    def _positive(cls, value, default):
        result = cls._number(value, default)
        return result if result > 0.0 else float(default)

    @classmethod
    def _nonnegative(cls, value, default):
        result = cls._number(value, default)
        return result if result >= 0.0 else float(default)

    @staticmethod
    def _mapping(value):
        return value if isinstance(value, dict) else {}

    def _expectation(self, context, side, baseline):
        other = "away" if side == "home" else "home"
        own = self._mapping(context.get(side))
        opponent = self._mapping(context.get(other))

        expected_scope = context.get(
            side + "_expected_scope",
            context.get("score_scope", context.get("scope", "half_1")),
        )
        mean = baseline
        if expected_scope == "half_1":
            mean = self._nonnegative(
                context.get(side + "_expected"), baseline
            )
        if mean == 0.0:
            return 0.0

        factors = (
            self._positive(context.get("pace_factor"), 1.0),
            self._positive(context.get(side + "_exposure_factor"), 1.0),
            self._positive(own.get("attack_factor"), 1.0),
        )
        defense = self._positive(opponent.get("defense_factor"), 1.0)
        log_adjustment = sum(math.log(factor) for factor in factors)
        log_adjustment -= math.log(defense)

        own_rest = self._nonnegative(context.get(side + "_rest_days"), 0.0)
        other_rest = self._nonnegative(
            context.get(other + "_rest_days"), 0.0
        )
        rest_difference = math.log1p(own_rest) - math.log1p(other_rest)

        weather = self._mapping(context.get("weather"))
        wind = self._nonnegative(
            context.get("wind_speed", weather.get("wind_speed")), 0.0
        )
        dome = context.get("is_dome", weather.get("is_dome", False))
        if dome is True:
            wind = 0.0

        # A temperature effect requires an explicit baseline; no undocumented
        # unit convention or "comfortable temperature" is imposed.
        temperature_delta = self._number(
            context.get("temperature_delta"), 0.0
        )
        covariates = {
            "rest_difference": rest_difference,
            "wind_speed": wind,
            "temperature_delta": temperature_delta,
        }
        for name, value in covariates.items():
            coefficient = self._number(self._coefficients.get(name), 0.0)
            log_adjustment += coefficient * value

        log_mean = math.log(mean) + log_adjustment
        if not math.isfinite(log_mean):
            return baseline
        try:
            adjusted = math.exp(log_mean)
        except OverflowError:
            return baseline
        return adjusted if math.isfinite(adjusted) else baseline

    @staticmethod
    @lru_cache(maxsize=256)
    def _score_pmf(mean, dispersion, skewness):
        """
        Solve the finite-lattice entropy dual using analytic covariance
        derivatives. Numerical support follows floating-point tail resolution.

        If the requested moments are infeasible, retain the closest attained
        exponential-family distribution. Every returned PMF remains valid;
        unattainable moments are never represented as successfully matched.
        """
        if mean == 0.0:
            result = np.array([1.0], dtype=np.float64)
            result.setflags(write=False)
            return result

        variance = mean * dispersion

        # Any integer-valued variable has this minimum variance at fixed mean.
        fraction = mean - math.floor(mean)
        minimum_variance = fraction * (1.0 - fraction)
        if variance <= minimum_variance:
            lower = int(math.floor(mean))
            upper = int(math.ceil(mean))
            result = np.zeros(upper + 1, dtype=np.float64)
            result[lower] += 1.0 - fraction
            result[upper] += fraction
            result.setflags(write=False)
            return result

        scale = math.sqrt(variance)
        numerical_radius = math.sqrt(
            -2.0 * math.log(np.finfo(np.float64).eps)
        )
        upper = int(math.ceil(mean + numerical_radius * scale))
        upper = max(upper, int(math.ceil(mean)) + 1)

        scores = np.arange(upper + 1, dtype=np.float64)
        z = (scores - mean) / scale
        features = np.column_stack((z, z * z, z * z * z))
        target = np.array([0.0, 1.0, skewness], dtype=np.float64)

        # The Gaussian reference stabilizes the parameterization; its
        # quadratic term lies in the fitted sufficient-statistic span.
        reference = -0.5 * z * z
        cached_theta = None
        cached_residual = None
        cached_jacobian = None

        def calculate(theta):
            nonlocal cached_theta, cached_residual, cached_jacobian
            if cached_theta is not None and np.array_equal(
                theta, cached_theta
            ):
                return cached_residual, cached_jacobian

            logits = reference + features @ theta
            probabilities = np.exp(logits - logsumexp(logits))
            moments = probabilities @ features
            centered = features - moments
            covariance = centered.T @ (
                probabilities[:, None] * centered
            )

            cached_theta = theta.copy()
            cached_residual = moments - target
            cached_jacobian = covariance
            return cached_residual, cached_jacobian

        solution = least_squares(
            fun=lambda theta: calculate(theta)[0],
            jac=lambda theta: calculate(theta)[1],
            x0=np.zeros(3, dtype=np.float64),
            ftol=math.sqrt(np.finfo(np.float64).eps),
            xtol=math.sqrt(np.finfo(np.float64).eps),
            gtol=math.sqrt(np.finfo(np.float64).eps),
            # Numerical work budget, not a probability or betting clamp.
            max_nfev=64,
        )
        logits = reference + features @ solution.x
        probabilities = np.exp(logits - logsumexp(logits))
        probabilities /= probabilities.sum()
        probabilities.setflags(write=False)
        return probabilities

    def predict_distribution(
        self, game_context: Dict[str, Any]
    ) -> DiscreteDistribution:
        context = self._mapping(game_context)

        baseline_home = self._positive(context.get("baseline_home"), 14.00)
        baseline_away = self._positive(context.get("baseline_away"), 12.50)
        home_mean = self._expectation(context, "home", baseline_home)
        away_mean = self._expectation(context, "away", baseline_away)

        dispersion = self._positive(context.get("dispersion_index"), 0.275)
        skewness = self._number(context.get("score_skewness"), -0.064)

        # Resource validation rejects malformed optional inputs by reverting
        # to supplied empirical defaults. These are allocation limits, not
        # valuation filters, odds caps, or probability clipping.
        max_axis_length = 512
        radius = math.sqrt(-2.0 * math.log(self._EPS))

        def safe_mean(mean, baseline):
            projected = mean + radius * math.sqrt(mean * dispersion)
            if not math.isfinite(projected) or projected >= max_axis_length:
                return baseline
            return mean

        home_mean = safe_mean(home_mean, 14.00)
        away_mean = safe_mean(away_mean, 12.50)

        largest_mean = max(home_mean, away_mean)
        projected = largest_mean + radius * math.sqrt(
            largest_mean * dispersion
        )
        if not math.isfinite(projected) or projected >= max_axis_length:
            dispersion = 0.275

        home_pmf = self._score_pmf(home_mean, dispersion, skewness)

        # Away scores are a nuisance coordinate for home-total settlement.
        # Linear interpolation supplies the requested away expectation
        # without inventing an unidentified away dispersion or dependence.
        away_lower = int(math.floor(away_mean))
        away_upper = int(math.ceil(away_mean))
        away_fraction = away_mean - away_lower
        away_pmf = np.zeros(away_upper + 1, dtype=np.float64)
        away_pmf[away_lower] += 1.0 - away_fraction
        away_pmf[away_upper] += away_fraction

        scores = np.multiply.outer(home_pmf, away_pmf)
        scores /= scores.sum()

        # Rows are home points; columns are away points. Settlement, push
        # handling, probability bounds and EV retain the inherited semantics.
        return DiscreteDistribution.from_scores(scores)