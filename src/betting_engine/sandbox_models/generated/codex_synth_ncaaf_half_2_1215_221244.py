from typing import Any, Dict, Iterable, Mapping, Optional, Sequence

import math
import numpy as np
from scipy.optimize import brentq, least_squares, minimize
from scipy.special import gammaln, logsumexp

from betting_engine.sandbox_models.base import BaseCandidateModel, DiscreteDistribution, build_universal_score_lattice


class codex_synth_ncaaf_half_2_1215_221244(BaseCandidateModel):
    """
    Independent, moment-anchored second-half home scoring model.

    Important identification limits
    --------------------------------
    Aggregate wager residuals cannot identify conditional scoring corrections,
    rest effects, game-state effects, or out-of-sample betting performance.
    Consequently, the reported over residual is NOT subtracted from every over
    probability. Such a correction would generally violate complementary
    over/under probabilities and would ignore wager-selection effects.

    A compound Poisson process with nonnegative scoring increments cannot
    reproduce the supplied underdispersion:

        Var(S) / E(S) = E(J**2) / E(J).

    With J in {0, 3, 7}, this ratio is at least 3, versus the observed 0.272.
    This implementation therefore uses a constrained discrete exponential
    family instead of that incompatible mechanism.

    At the empirical baseline, the home distribution matches the supplied
    mean, dispersion, and skewness. Context changes its location and scale;
    exponential tilting enforces the requested conditional mean exactly.
    Away scores are an independent nuisance marginal used only to construct
    the engine's score matrix. This class is intended exclusively for
    home-total markets.

    Input conventions
    -----------------
    * home_expected / away_expected: SECOND-HALF expected points.
    * tempo_factor / pace_factor: positive dimensionless exposure multipliers.
      Raw pace is used only when accompanied by baseline_pace.
    * home.attack and away.defense: positive strength indices. Supply matching
      baseline_attack / baseline_defense when they are not relative indices.
      Larger defense means stronger defense.
    * expected_includes_exposures defaults to True, preventing duplicate
      adjustment of an already contextual expected-points forecast.
    * halftime_margin, or halftime_home_score and halftime_away_score, refer
      to the actual margin entering the second half.
    * Rest and game-state coefficients start at zero because the supplied
      summaries do not identify their magnitudes. Optional fit() estimates
      them from pregame/halftime contexts and realized second-half scores.

    No market odds, market lines, or bookmaker probabilities enter forecasts.
    No profitability, calibration, or hardware latency guarantee is implied.
    """

    FEATURE_NAMES = (
        "intercept",
        "home_expectation",
        "away_expectation",
        "tempo",
        "home_attack",
        "away_defense",
        "rest",
        "leading_margin",
        "trailing_margin",
    )

    def __init__(
        self,
        model_id: str = "codex_synth_ncaaf_half_2_1215_221244",
        version: str = "1.0.0",
        league: str = "NCAAF",
        scope: str = "half_2",
        family: str = "home_total",
        coefficients: Optional[Mapping[str, float]] = None,
    ):
        super().__init__(
            model_id=model_id,
            version=version,
            league=league,
            scope=scope,
            family=family,
        )
        self.baseline_home = 14.0
        self.baseline_away = 12.5
        self.dispersion = 0.272
        self.skewness = -0.075

        self._eps = np.finfo(np.float64).eps
        self._tolerance = math.sqrt(self._eps)
        self._tail_radius = math.sqrt(-2.0 * math.log(self._eps))

        self._beta = np.zeros(len(self.FEATURE_NAMES), dtype=np.float64)
        for name in ("home_expectation", "tempo", "home_attack", "away_defense"):
            self._beta[self.FEATURE_NAMES.index(name)] = 1.0

        if isinstance(coefficients, Mapping):
            for index, name in enumerate(self.FEATURE_NAMES):
                self._beta[index] = self._number(
                    coefficients.get(name), self._beta[index]
                )

        self._shape = self._initialize_shape()
        self.fit_diagnostics_: Dict[str, Any] = {"fitted": False}

    @staticmethod
    def _number(value: Any, default: float) -> float:
        try:
            result = float(value)
        except (TypeError, ValueError, OverflowError):
            return float(default)
        return result if math.isfinite(result) else float(default)

    @classmethod
    def _positive(cls, value: Any, default: float) -> float:
        result = cls._number(value, default)
        return result if result > 0.0 else float(default)

    @staticmethod
    def _mapping(value: Any) -> Mapping[str, Any]:
        return value if isinstance(value, Mapping) else {}

    @staticmethod
    def _normalize(log_weights: np.ndarray) -> np.ndarray:
        probabilities = np.exp(log_weights - logsumexp(log_weights))
        # Renormalization corrects floating-point summation, not model odds.
        return probabilities / probabilities.sum(dtype=np.float64)

    def _support(self, mean: float, variance: float) -> np.ndarray:
        upper = math.ceil(mean + self._tail_radius * math.sqrt(variance))
        upper = max(upper, math.floor(mean) + 1)
        return np.arange(upper + 1, dtype=np.float64)

    def _initialize_shape(self) -> np.ndarray:
        """Fit three natural parameters to the supplied baseline moments."""
        mean = self.baseline_home
        sd = math.sqrt(self.dispersion * mean)
        scores = self._support(mean, sd * sd)
        z = (scores - mean) / sd
        sufficient = np.column_stack((z, z * z, z * z * z))
        target = np.array((0.0, 1.0, self.skewness))

        def residual(theta: np.ndarray) -> np.ndarray:
            p = self._normalize(sufficient @ theta)
            return p @ sufficient - target

        def jacobian(theta: np.ndarray) -> np.ndarray:
            p = self._normalize(sufficient @ theta)
            expectation = p @ sufficient
            centered = sufficient - expectation
            return centered.T @ (p[:, None] * centered)

        solution = least_squares(
            residual,
            x0=np.array((0.0, -0.5, 0.0)),
            jac=jacobian,
            ftol=self._eps,
            xtol=self._eps,
            gtol=self._eps,
        )
        error = float(np.linalg.norm(residual(solution.x), ord=np.inf))
        if not np.all(np.isfinite(solution.x)) or error > self._tolerance:
            raise RuntimeError("Baseline scoring-moment solver did not converge.")

        # A nonpositive cubic coefficient gives a summable right tail.
        if solution.x[2] > 0.0:
            raise RuntimeError("Baseline moment solution has an invalid right tail.")

        self.baseline_moment_error_ = error
        return solution.x.copy()

    def _features(self, context: Mapping[str, Any]) -> np.ndarray:
        home = self._mapping(context.get("home"))
        away = self._mapping(context.get("away"))

        baseline_h = self._positive(
            context.get("baseline_home"), self.baseline_home
        )
        baseline_a = self._positive(
            context.get("baseline_away"), self.baseline_away
        )
        expected_h = self._positive(context.get("home_expected"), baseline_h)
        expected_a = self._positive(context.get("away_expected"), baseline_a)

        tempo = self._positive(
            context.get("tempo_factor", context.get("pace_factor")), 1.0
        )
        if context.get("baseline_pace") is not None:
            pace_base = self._positive(context.get("baseline_pace"), 1.0)
            tempo = self._positive(context.get("pace"), pace_base) / pace_base

        attack_base = self._positive(home.get("baseline_attack"), 1.0)
        defense_base = self._positive(away.get("baseline_defense"), 1.0)
        attack = self._positive(home.get("attack"), attack_base) / attack_base
        defense = (
            self._positive(away.get("defense"), defense_base) / defense_base
        )

        if context.get("expected_includes_exposures", True):
            tempo = attack = defense = 1.0

        rest_h = self._number(context.get("home_rest_days"), float("nan"))
        rest_a = self._number(context.get("away_rest_days"), float("nan"))
        rest_difference = 0.0
        if (
            math.isfinite(rest_h)
            and math.isfinite(rest_a)
            and rest_h >= 0.0
            and rest_a >= 0.0
            and rest_h + rest_a > 0.0
        ):
            rest_difference = (rest_h - rest_a) / (rest_h + rest_a)

        margin = self._number(context.get("halftime_margin"), float("nan"))
        if not math.isfinite(margin):
            score_h = self._number(
                context.get("halftime_home_score"), float("nan")
            )
            score_a = self._number(
                context.get("halftime_away_score"), float("nan")
            )
            margin = (
                score_h - score_a
                if math.isfinite(score_h) and math.isfinite(score_a)
                else 0.0
            )

        margin_scale = self.baseline_home + self.baseline_away
        # These hinges distinguish observable leading/trailing mechanisms;
        # they do not impose betting filters or probability bounds.
        leading = max(margin, 0.0) / margin_scale
        trailing = max(-margin, 0.0) / margin_scale

        return np.array(
            (
                1.0,
                math.log(expected_h / self.baseline_home),
                math.log(expected_a / self.baseline_away),
                math.log(tempo),
                math.log(attack),
                -math.log(defense),
                rest_difference,
                leading,
                trailing,
            ),
            dtype=np.float64,
        )

    def _home_pmf(self, mean: float) -> np.ndarray:
        """
        Construct a coherent integer PMF and enforce its conditional mean.

        Variance scales initially as dispersion * mean. Discreteness and the
        boundary at zero can prevent exact variance/skew matching away from
        the baseline; the algorithm preserves feasibility rather than forcing
        impossible moments.
        """
        variance = self.dispersion * mean
        sd = math.sqrt(variance)
        scores = self._support(mean, variance)

        while True:
            z = (scores - mean) / sd
            base = (
                self._shape[0] * z
                + self._shape[1] * z * z
                + self._shape[2] * z * z * z
            )

            def equation(tilt: float) -> float:
                return float(self._normalize(base + tilt * z) @ z)

            lower, upper = -1.0, 1.0
            while equation(lower) > 0.0:
                lower *= 2.0
            while equation(upper) < 0.0:
                upper *= 2.0

            tilt = brentq(
                equation,
                lower,
                upper,
                xtol=self._eps,
                rtol=4.0 * self._eps,
            )
            p = self._normalize(base + tilt * z)

            # Bound omitted right-tail mass using the decreasing adjacent
            # weight ratio of the eventual concave log-PMF.
            next_score = scores[-1] + 1.0
            next_z = (next_score - mean) / sd
            next_log_weight = (
                (self._shape[0] + tilt) * next_z
                + self._shape[1] * next_z**2
                + self._shape[2] * next_z**3
            )
            last_log_weight = float(base[-1] + tilt * z[-1])
            log_ratio = next_log_weight - last_log_weight
            curvature = (
                2.0 * self._shape[1] + 6.0 * self._shape[2] * z[-1]
            )
            if log_ratio < 0.0 and curvature <= 0.0:
                ratio = math.exp(log_ratio)
                tail_bound = p[-1] * ratio / (-math.expm1(log_ratio))
                if tail_bound <= self._eps:
                    return p

            scores = np.arange(2 * len(scores), dtype=np.float64)

    def _away_pmf(self, mean: float) -> np.ndarray:
        """Poisson nuisance marginal; it does not change home-total pricing."""
        scores = self._support(mean, mean)
        while True:
            log_weights = scores * math.log(mean) - gammaln(scores + 1.0)
            p = self._normalize(log_weights)
            ratio = mean / (scores[-1] + 1.0)
            if ratio < 1.0 and p[-1] * ratio / (1.0 - ratio) <= self._eps:
                return p
            scores = np.arange(2 * len(scores), dtype=np.float64)

    def predict_distribution(
        self, game_context: Dict[str, Any]
    ) -> DiscreteDistribution:
        context = self._mapping(game_context)
        features = self._features(context)
        log_mean = math.log(self.baseline_home) + float(features @ self._beta)

        # Missing or nonfinite optional inputs use defaults in _features.
        # Overflow from externally supplied coefficients is an explicit model
        # configuration error rather than a silently clamped prediction.
        try:
            home_mean = math.exp(log_mean)
        except OverflowError as error:
            raise ArithmeticError("Conditional home mean overflowed.") from error
        if not math.isfinite(home_mean) or home_mean <= 0.0:
            raise ArithmeticError("Conditional home mean is not representable.")

        away_baseline = self._positive(
            context.get("baseline_away"), self.baseline_away
        )
        away_mean = self._positive(context.get("away_expected"), away_baseline)

        home_p = self._home_pmf(home_mean)
        away_p = self._away_pmf(away_mean)
        score_matrix = np.multiply.outer(home_p, away_p)
        score_matrix /= score_matrix.sum(dtype=np.float64)

        if (
            not np.all(np.isfinite(score_matrix))
            or np.any(score_matrix < 0.0)
            or abs(float(score_matrix.sum()) - 1.0) > self._tolerance
        ):
            raise ArithmeticError("Invalid joint scoring distribution.")

        return DiscreteDistribution.from_scores(score_matrix)

    def fit(
        self,
        contexts: Iterable[Dict[str, Any]],
        home_points: Sequence[float],
    ) -> "codex_synth_ncaaf_half_2_1215_221244":
        """
        Optional conditional-mean estimation using realized HALF-2 scores.

        Uses Poisson quasi-likelihood only as a proper conditional-mean
        estimating objective; it does not assume Poisson scoring variance.
        Rank-deficient feature directions retain their initial coefficients.

        Train only on chronologically prior, representative game outcomes.
        Selected settled wagers are not an unbiased scoring training sample.
        Dispersion/skewness remain anchored to the supplied empirical moments.
        Evaluate closing-market Brier skill and betting returns separately on
        untouched chronological data, with game-level uncertainty estimates.
        """
        rows = [self._features(self._mapping(c)) for c in contexts]
        y = np.asarray(home_points, dtype=np.float64)
        if not rows or y.ndim != 1 or len(rows) != len(y):
            raise ValueError("Provide equally sized, nonempty contexts and scores.")
        if (
            not np.all(np.isfinite(y))
            or np.any(y < 0.0)
            or np.any(y != np.floor(y))
            or not np.any(y > 0.0)
        ):
            raise ValueError("Training scores must be nonnegative integer points.")

        x = np.vstack(rows)
        _, singular_values, right_vectors = np.linalg.svd(
            x, full_matrices=False
        )
        rank_tolerance = (
            self._eps * max(x.shape) * float(singular_values[0])
        )
        basis = right_vectors[singular_values > rank_tolerance].T
        reduced = x @ basis
        initial_beta = self._beta.copy()
        initial_eta = math.log(self.baseline_home) + x @ initial_beta

        def objective(delta: np.ndarray):
            eta = initial_eta + reduced @ delta
            with np.errstate(over="ignore", invalid="ignore"):
                mu = np.exp(eta)
                loss = np.mean(mu - y * eta)
                gradient = reduced.T @ (mu - y) / len(y)
            return float(loss), gradient

        solution = minimize(
            objective,
            np.zeros(basis.shape[1], dtype=np.float64),
            jac=True,
            method="BFGS",
        )
        gradient_error = float(np.linalg.norm(solution.jac, ord=np.inf))
        if (
            not np.isfinite(solution.fun)
            or not np.all(np.isfinite(solution.x))
            or (
                not solution.success
                and gradient_error > self._tolerance * (1.0 + float(y.mean()))
            )
        ):
            raise RuntimeError(
                "Conditional-mean fit failed; existing parameters were retained."
            )

        candidate_beta = initial_beta + basis @ solution.x
        if not np.all(np.isfinite(candidate_beta)):
            raise RuntimeError("Nonfinite fitted coefficients; model unchanged.")

        self._beta = candidate_beta
        self.fit_diagnostics_ = {
            "fitted": True,
            "observations": len(y),
            "identified_rank": int(basis.shape[1]),
            "mean_objective": float(solution.fun),
            "gradient_error": gradient_error,
            "coefficients": dict(zip(self.FEATURE_NAMES, self._beta.tolist())),
            "out_of_sample_validated": False,
        }
        return self