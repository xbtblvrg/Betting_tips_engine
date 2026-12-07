from typing import Any, Dict, Mapping, Tuple
import math

import numpy as np
from scipy.optimize import least_squares
from scipy.special import gammaln, logsumexp
from scipy.stats import poisson

from betting_engine.sandbox_models.base import BaseCandidateModel, DiscreteDistribution, build_universal_score_lattice


class codex_synth_nhl_regulation_1207_184830(BaseCandidateModel):
    """
    Deterministic, market-independent regulation home-goal model.

    The default home distribution is the information projection of a Poisson
    reference onto the supplied mean, variance and third-central-moment
    constraints. This permits an underdispersed body and positive skew
    simultaneously.

    Situational decreases in scoring exposure thin the baseline count.
    Increases add independent scoring opportunities. These transformations
    preserve nonnegative integer support and have explicit moment identities.

    Important identification limits:
      * Wager-level residual summaries cannot identify a score-state hazard,
        a goalie-pull time, or side-specific probability corrections.
      * The supplied goal moments must describe regulation home goals in an
        appropriately sampled population, rather than selected wagers.
      * Neither zero future calibration residual nor positive closing-market
        Brier skill can be guaranteed without chronological validation.

    Feature conventions:
      * home_expected / away_expected are unconditional regulation means.
      * Team attack and defense values are positive rate multipliers;
        defense > 1 means more goals conceded.
      * Explicit home_attack_multiplier, away_defense_multiplier, etc.
        take precedence over nested home/away attack/defense values.
      * pace_multiplier or tempo_multiplier scales both scoring means.
      * rest_log_rate_coefficient is an externally estimated coefficient,
        defaulting to zero because no rest-effect estimate was supplied.
      * Set expected_includes_situational_features=True to avoid applying
        multipliers already incorporated in expected-goal inputs.

    Numerical support truncation is controlled by floating-point precision,
    not by market lines, odds, or arbitrary probability clipping.
    """

    _HOME_MEAN = 3.10
    _AWAY_MEAN = 2.80
    _DISPERSION = 0.469
    _SKEWNESS = 0.473
    _TAIL_TOLERANCE = np.finfo(np.float64).eps
    _SOLVER_TOLERANCE = math.sqrt(np.finfo(np.float64).eps)

    def __init__(
        self,
        model_id="codex_synth_nhl_regulation_1207_184830",
        version="1.0.0",
        league="NHL",
        scope="regulation",
        family="home_total",
    ):
        super().__init__(
            model_id=model_id,
            version=version,
            league=league,
            scope=scope,
            family=family,
        )
        self._home_reference = self._build_home_reference()
        self._cache_key = None
        self._cache_scores = None

    @staticmethod
    def _number(value: Any, default: float) -> float:
        if isinstance(value, (bool, np.bool_)):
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
    def _normalize(probabilities: np.ndarray) -> np.ndarray:
        probabilities = np.asarray(probabilities, dtype=np.float64)
        total = float(np.sum(probabilities))
        if (
            probabilities.ndim != 1
            or not np.all(np.isfinite(probabilities))
            or np.any(probabilities < 0.0)
            or not math.isfinite(total)
            or total <= 0.0
        ):
            raise ArithmeticError("Invalid internally computed probability mass.")
        return probabilities / total

    @classmethod
    def _poisson_pmf(cls, mean: float) -> np.ndarray:
        if mean == 0.0:
            return np.ones(1, dtype=np.float64)
        endpoint = int(poisson.isf(cls._TAIL_TOLERANCE, mean))
        counts = np.arange(endpoint + 1, dtype=np.float64)
        log_mass = counts * math.log(mean) - mean - gammaln(counts + 1.0)
        return cls._normalize(np.exp(log_mass - logsumexp(log_mass)))

    @classmethod
    def _build_home_reference(cls) -> np.ndarray:
        mean = cls._HOME_MEAN
        variance = mean * cls._DISPERSION
        standard_deviation = math.sqrt(variance)

        # The reference's omitted Poisson mass is below machine precision.
        reference = cls._poisson_pmf(mean)
        counts = np.arange(reference.size, dtype=np.float64)
        standardized = (counts - mean) / standard_deviation
        features = np.column_stack(
            (standardized, standardized**2, standardized**3)
        )
        target = np.array([0.0, 1.0, cls._SKEWNESS])
        log_reference = (
            counts * math.log(mean) - mean - gammaln(counts + 1.0)
        )

        def moments_and_covariance(parameters):
            logits = log_reference + features @ parameters
            probabilities = np.exp(logits - logsumexp(logits))
            moments = probabilities @ features
            centered = features - moments
            covariance = (centered.T * probabilities) @ centered
            return moments, covariance

        def residual(parameters):
            moments, _ = moments_and_covariance(parameters)
            return moments - target

        def jacobian(parameters):
            _, covariance = moments_and_covariance(parameters)
            return covariance

        # A quadratic start narrows the Poisson body toward the observed
        # variance. The solver determines all three moment multipliers.
        initial = np.array(
            [0.0, (cls._DISPERSION - 1.0) / 2.0, 0.0],
            dtype=np.float64,
        )
        fitted = least_squares(
            residual,
            initial,
            jac=jacobian,
            ftol=cls._SOLVER_TOLERANCE,
            xtol=cls._SOLVER_TOLERANCE,
            gtol=cls._SOLVER_TOLERANCE,
            x_scale="jac",
        )
        logits = log_reference + features @ fitted.x
        probabilities = cls._normalize(
            np.exp(logits - logsumexp(logits))
        )
        error = float(
            np.linalg.norm(probabilities @ features - target, ord=np.inf)
        )
        if error > math.sqrt(cls._SOLVER_TOLERANCE):
            raise ArithmeticError(
                "The internal empirical-moment projection did not converge."
            )
        probabilities.setflags(write=False)
        return probabilities

    @classmethod
    def _team_multiplier(
        cls,
        context: Mapping[str, Any],
        team: str,
        feature: str,
    ) -> float:
        nested = context.get(team, {})
        if not isinstance(nested, Mapping):
            nested = {}
        default = cls._positive(nested.get(feature), 1.0)
        return cls._positive(
            context.get(f"{team}_{feature}_multiplier"), default
        )

    @classmethod
    def _expected_goals(
        cls, context: Mapping[str, Any]
    ) -> Tuple[float, float]:
        baseline_home = cls._positive(
            context.get("baseline_home"), cls._HOME_MEAN
        )
        baseline_away = cls._positive(
            context.get("baseline_away"), cls._AWAY_MEAN
        )
        home_mean = cls._nonnegative(
            context.get("home_expected"), baseline_home
        )
        away_mean = cls._nonnegative(
            context.get("away_expected"), baseline_away
        )

        if context.get("expected_includes_situational_features", False):
            return home_mean, away_mean

        pace = cls._positive(
            context.get(
                "pace_multiplier",
                context.get("tempo_multiplier", 1.0),
            ),
            1.0,
        )
        home_attack = cls._team_multiplier(context, "home", "attack")
        home_defense = cls._team_multiplier(context, "home", "defense")
        away_attack = cls._team_multiplier(context, "away", "attack")
        away_defense = cls._team_multiplier(context, "away", "defense")

        home_rest = cls._nonnegative(context.get("home_rest_days"), 0.0)
        away_rest = cls._nonnegative(context.get("away_rest_days"), 0.0)
        rest_coefficient = cls._number(
            context.get("rest_log_rate_coefficient"), 0.0
        )
        rest_effect = rest_coefficient * (
            math.log1p(home_rest) - math.log1p(away_rest)
        )

        def scaled_mean(mean, attack, defense, rest):
            if mean == 0.0:
                return 0.0
            log_mean = (
                math.log(mean)
                + math.log(attack)
                + math.log(defense)
                + math.log(pace)
                + rest
            )
            try:
                result = math.exp(log_mean)
            except OverflowError:
                return mean
            return result if math.isfinite(result) else mean

        return (
            scaled_mean(home_mean, home_attack, away_defense, rest_effect),
            scaled_mean(away_mean, away_attack, home_defense, -rest_effect),
        )

    def _home_pmf(self, target_mean: float) -> np.ndarray:
        reference = self._home_reference
        baseline_mean = self._HOME_MEAN

        if target_mean == 0.0:
            return np.ones(1, dtype=np.float64)
        if target_mean == baseline_mean:
            return reference

        if target_mean > baseline_mean:
            # H = H_baseline + J, J ~ Poisson(target_mean - baseline).
            # Independent incremental opportunities increase both variance
            # and third cumulant by their mean.
            increment = self._poisson_pmf(target_mean - baseline_mean)
            return self._normalize(np.convolve(reference, increment))

        # H | H_baseline=n ~ Binomial(n, exposure).
        # E[H] = exposure * E[H_baseline]
        # Var(H) = exposure^2 Var(H_baseline)
        #          + exposure(1-exposure) E[H_baseline].
        exposure = target_mean / baseline_mean
        source = np.arange(reference.size, dtype=np.float64)[None, :]
        outcome = np.arange(reference.size, dtype=np.float64)[:, None]
        valid = outcome <= source
        log_transition = np.full(
            (reference.size, reference.size), -np.inf
        )
        source_grid, outcome_grid = np.broadcast_arrays(source, outcome)
        n = source_grid[valid]
        k = outcome_grid[valid]
        log_transition[valid] = (
            gammaln(n + 1.0)
            - gammaln(k + 1.0)
            - gammaln(n - k + 1.0)
            + k * math.log(exposure)
            + (n - k) * math.log1p(-exposure)
        )
        return self._normalize(np.exp(log_transition) @ reference)

    def predict_distribution(
        self, game_context: Dict[str, Any]
    ) -> DiscreteDistribution:
        context = game_context if isinstance(game_context, Mapping) else {}
        home_mean, away_mean = self._expected_goals(context)
        cache_key = (home_mean, away_mean)

        if cache_key == self._cache_key and self._cache_scores is not None:
            return DiscreteDistribution.from_scores(
                dict(self._cache_scores)
            )

        home_pmf = self._home_pmf(home_mean)

        # Away goals provide a normalized nuisance marginal for the score
        # interface. No away dispersion or cross-team covariance estimate
        # was supplied. Home-total prices depend only on the home marginal.
        away_pmf = self._poisson_pmf(away_mean)
        joint = np.multiply.outer(home_pmf, away_pmf)
        joint /= float(joint.sum())

        # Retaining every integer goal total preserves push probability.
        # Odds, side and line never enter the predictive distribution.
        scores = {
            (int(home_goals), int(away_goals)): float(probability)
            for (home_goals, away_goals), probability in np.ndenumerate(joint)
            if probability > 0.0
        }
        total = math.fsum(scores.values())
        scores = {
            score: probability / total
            for score, probability in scores.items()
        }

        self._cache_key = cache_key
        self._cache_scores = scores
        return DiscreteDistribution.from_scores(dict(scores))