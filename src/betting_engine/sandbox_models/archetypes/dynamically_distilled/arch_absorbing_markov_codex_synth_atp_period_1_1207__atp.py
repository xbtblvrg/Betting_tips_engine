from functools import lru_cache
import math
from typing import Any, Dict, Mapping, Optional, Tuple

import numpy as np
from scipy.optimize import least_squares
from scipy.special import expit

from betting_engine.sandbox_models.base import BaseCandidateModel, DiscreteDistribution, build_universal_score_lattice


class codex_synth_atp_period_1_1207_210543(BaseCandidateModel):
    """
    Exact ATP first-set score model with alternating service and a 6-6 tiebreak.

    Default parameters are initialized from the supplied expected-game anchors.
    Forecasts are independent of bookmaker odds and handicap lines. The inherited
    market evaluator must apply the contract line to the returned score matrix.

    Important identification limitations
    ------------------------------------
    Aggregate betting residuals do not identify serve probabilities, causal
    situational effects, or an out-of-sample calibration correction. Consequently,
    this class does not turn the reported home-side loss into a fitted side bias,
    invent rest/weather coefficients, or promise future Brier skill or ROI.

    The reported dispersion index cannot safely be imposed on first-set margins.
    If interpreted as Var(M)/E[M], the supplied anchors imply:
        E[M] = 0.45
        Var(M) = 26.427 * 0.45 = 11.89215
        E[M**2] = 12.09465.
    However, every legal terminal score satisfies
        M**2 <= 66 - 5 * (home_games + away_games),
    so those anchors require E[M**2] <= 10.65. These moments are incompatible.
    The model therefore reports the discrepancy rather than manufacturing an
    impossible distribution. Skewness also needs a defined sampling population
    before it can be used as a score-distribution calibration target.

    Optional model inputs
    ---------------------
    home_serve_point_win / away_serve_point_win:
        Opponent-adjusted point-win probabilities on each player's own serve.
        Interior probabilities override the corresponding inferred probability.

    home_expected / away_expected:
        Expected FIRST-SET games, not match games. Their deviations from the
        supplied baselines are translated through the baseline score Jacobian.

    home / away:
        Optional dictionaries with positive multiplicative attack and defense
        indices. Defense > 1 denotes stronger return defense.

    feature_coefficients:
        Constructor mapping of independently estimated point-logit effects:
        attack_defense, rest_days, tempo, pace, wind_speed, temp, is_dome.
        Defaults are zero because the aggregate evidence does not identify them.

    serve_logit_covariance:
        Optional constructor 2x2 covariance for uncertainty in opponent-adjusted
        serve logits. Gaussian quadrature integrates this uncertainty without
        Monte Carlo simulation.

    first_server:
        "home", "away", or unknown. Unknown averages both service orders equally.

    Computational work is bounded by small tennis state spaces. Deployment
    latency and inherited settlement semantics must still be measured against
    the actual betting-engine installation.
    """

    SEGMENT = "ATP|period_1|spreads"
    HOME_ANCHOR = 5.76
    AWAY_ANCHOR = 5.31
    REPORTED_DISPERSION = 26.427
    REPORTED_SKEWNESS = -0.102

    def __init__(
        self,
        model_id: str = "codex_synth_atp_period_2_1207_211648",
        version: str = "1.0.0",
        league: str = "ATP",
        scope: str = "period_1",
        family: str = "spreads",
        feature_coefficients: Optional[Mapping[str, float]] = None,
        serve_logit_covariance: Optional[Any] = None,
        quadrature_order: int = 5,
    ) -> None:
        super().__init__(
            model_id=model_id,
            version=version,
            league=league,
            scope=scope,
            family=family,
        )

        self._coefficients = {}
        if isinstance(feature_coefficients, Mapping):
            for name in (
                "attack_defense",
                "rest_days",
                "tempo",
                "pace",
                "wind_speed",
                "temp",
                "is_dome",
            ):
                self._coefficients[name] = self._number(
                    feature_coefficients.get(name), 0.0
                )

        logits, jacobian_inverse = self._baseline_parameters()
        self._baseline_logits = np.array(logits, dtype=float)
        self._jacobian_inverse = np.array(jacobian_inverse, dtype=float)
        self._offsets, self._weights = self._uncertainty_nodes(
            serve_logit_covariance, quadrature_order
        )

    @staticmethod
    def _number(value: Any, default: float) -> float:
        if isinstance(value, (bool, np.bool_)):
            return default
        try:
            result = float(value)
        except (TypeError, ValueError, OverflowError):
            return default
        return result if math.isfinite(result) else default

    @classmethod
    def _positive(cls, value: Any, default: float = 1.0) -> float:
        result = cls._number(value, default)
        return result if result > 0.0 else default

    @staticmethod
    def _mapping(value: Any) -> Mapping[str, Any]:
        return value if isinstance(value, Mapping) else {}

    @staticmethod
    def _hold_probability(point_probability: float) -> float:
        """Win before deuce, plus reach-deuce probability times deuce win."""
        p = point_probability
        q = 1.0 - p
        before_deuce = p**4 * (1.0 + 4.0 * q + 10.0 * q * q)
        reach_deuce = 20.0 * p**3 * q**3
        return before_deuce + reach_deuce * p * p / (p * p + q * q)

    @staticmethod
    def _tiebreak_probability(
        home_serve_point: float,
        away_serve_point: float,
        home_serves_first: bool,
    ) -> float:
        """
        Exact first-to-seven, win-by-two tiebreak.

        At tied scores of 6-6 and beyond, each successive two-point block
        contains one serve by each player. Its decisive probabilities therefore
        give a closed-form absorbing tail, independent of service order.
        """
        home_on_return = 1.0 - away_serve_point
        win_pair = home_serve_point * home_on_return
        lose_pair = (1.0 - home_serve_point) * away_serve_point
        decisive = win_pair + lose_pair
        if decisive == 0.0:
            # Limit at numerically saturated, perpetually tied point processes.
            tail = 0.5
        else:
            tail = win_pair / decisive

        value = np.zeros((8, 8), dtype=float)
        value[7, :6] = 1.0
        value[7, 6] = 1.0
        value[6, 6] = tail

        for total in range(11, -1, -1):
            lower = max(0, total - 6)
            upper = min(6, total)
            for home_points in range(lower, upper + 1):
                away_points = total - home_points
                first_player_serves = (
                    total == 0 or ((total - 1) // 2) % 2 == 1
                )
                home_serves = first_player_serves == home_serves_first
                p = home_serve_point if home_serves else home_on_return
                value[home_points, away_points] = (
                    p * value[home_points + 1, away_points]
                    + (1.0 - p) * value[home_points, away_points + 1]
                )
        return float(value[0, 0])

    @classmethod
    def _score_matrix(
        cls,
        home_serve_point: float,
        away_serve_point: float,
        first_home_probability: float,
    ) -> np.ndarray:
        """Return P(home games=i, away games=j), including legal 7-game sets."""
        home_hold = cls._hold_probability(home_serve_point)
        home_break = 1.0 - cls._hold_probability(away_serve_point)
        scores = np.zeros((8, 8), dtype=float)

        for home_first, order_weight in (
            (True, first_home_probability),
            (False, 1.0 - first_home_probability),
        ):
            if order_weight == 0.0:
                continue

            states = np.zeros((7, 7), dtype=float)
            states[0, 0] = order_weight

            for total in range(13):
                lower = max(0, total - 6)
                upper = min(6, total)
                for home_games in range(lower, upper + 1):
                    away_games = total - home_games
                    mass = states[home_games, away_games]
                    if mass == 0.0:
                        continue

                    if home_games == 6 and away_games == 6:
                        tie_home = cls._tiebreak_probability(
                            home_serve_point, away_serve_point, home_first
                        )
                        scores[7, 6] += mass * tie_home
                        scores[6, 7] += mass * (1.0 - tie_home)
                        continue

                    home_serves = (total % 2 == 0) == home_first
                    p_home_game = home_hold if home_serves else home_break

                    next_home = home_games + 1
                    home_mass = mass * p_home_game
                    if next_home >= 6 and next_home - away_games >= 2:
                        scores[next_home, away_games] += home_mass
                    else:
                        states[next_home, away_games] += home_mass

                    next_away = away_games + 1
                    away_mass = mass * (1.0 - p_home_game)
                    if next_away >= 6 and next_away - home_games >= 2:
                        scores[home_games, next_away] += away_mass
                    else:
                        states[home_games, next_away] += away_mass

        return scores

    @staticmethod
    def _expected_games(scores: np.ndarray) -> np.ndarray:
        games = np.arange(8, dtype=float)
        return np.array(
            [games @ scores.sum(axis=1), games @ scores.sum(axis=0)]
        )

    @staticmethod
    @lru_cache(maxsize=1)
    def _baseline_parameters() -> Tuple[Tuple[float, ...], Tuple[Tuple[float, ...], ...]]:
        cls = codex_synth_atp_period_1_1207_210543
        target = np.array([cls.HOME_ANCHOR, cls.AWAY_ANCHOR])

        def residual(logits: np.ndarray) -> np.ndarray:
            point_probabilities = expit(logits)
            scores = cls._score_matrix(
                float(point_probabilities[0]),
                float(point_probabilities[1]),
                0.5,
            )
            return cls._expected_games(scores) - target

        # Zero logits are the maximum-entropy initial point, not a tennis prior.
        fitted = least_squares(residual, np.zeros(2), method="trf")
        if not fitted.success or not np.all(np.isfinite(fitted.x)):
            raise RuntimeError("Unable to initialize the first-set anchor model.")

        tolerance = np.sqrt(np.finfo(float).eps) * np.linalg.norm(target)
        if np.linalg.norm(fitted.fun) > tolerance:
            raise RuntimeError("First-set anchors were not reproduced numerically.")

        inverse = np.linalg.pinv(fitted.jac)
        return (
            tuple(float(x) for x in fitted.x),
            tuple(tuple(float(x) for x in row) for row in inverse),
        )

    @staticmethod
    def _uncertainty_nodes(
        covariance: Any, order: int
    ) -> Tuple[np.ndarray, np.ndarray]:
        if covariance is None:
            return np.zeros((1, 2)), np.ones(1)

        try:
            matrix = np.asarray(covariance, dtype=float)
        except (TypeError, ValueError, OverflowError) as exc:
            raise ValueError("Serve-logit covariance must be a numeric 2x2 matrix.") from exc

        if matrix.shape != (2, 2) or not np.all(np.isfinite(matrix)):
            raise ValueError("Serve-logit covariance must be a finite 2x2 matrix.")
        if not np.allclose(matrix, matrix.T):
            raise ValueError("Serve-logit covariance must be symmetric.")

        eigenvalues, eigenvectors = np.linalg.eigh(matrix)
        tolerance = np.finfo(float).eps * max(1.0, np.linalg.norm(matrix))
        if eigenvalues.min() < -tolerance:
            raise ValueError("Serve-logit covariance must be positive semidefinite.")
        eigenvalues = np.maximum(eigenvalues, 0.0)

        if not np.any(eigenvalues):
            return np.zeros((1, 2)), np.ones(1)
        if isinstance(order, bool) or not isinstance(order, int) or order < 1:
            raise ValueError("Quadrature order must be a positive integer.")

        nodes, weights = np.polynomial.hermite.hermgauss(order)
        x, y = np.meshgrid(nodes, nodes, indexing="ij")
        standard_nodes = np.column_stack((x.ravel(), y.ravel())) * math.sqrt(2.0)
        factor = eigenvectors @ np.diag(np.sqrt(eigenvalues))
        offsets = standard_nodes @ factor.T
        combined_weights = np.outer(weights, weights).ravel() / math.pi
        combined_weights /= combined_weights.sum()
        return offsets, combined_weights

    def _serve_logits(self, context: Mapping[str, Any]) -> np.ndarray:
        home = self._mapping(context.get("home"))
        away = self._mapping(context.get("away"))

        baseline_home = self._number(context.get("baseline_home"), self.HOME_ANCHOR)
        baseline_away = self._number(context.get("baseline_away"), self.AWAY_ANCHOR)
        expected_home = self._number(context.get("home_expected"), baseline_home)
        expected_away = self._number(context.get("away_expected"), baseline_away)

        # Baselines are feature reference levels; the empirical anchors define
        # the initialized population. This is a local response approximation.
        deviation = np.array(
            [expected_home - baseline_home, expected_away - baseline_away]
        )
        with np.errstate(over="ignore", invalid="ignore"):
            shift = self._jacobian_inverse @ deviation
        logits = self._baseline_logits.copy()
        if np.all(np.isfinite(shift)):
            logits += shift

        attack_defense = self._coefficients.get("attack_defense", 0.0)
        logits[0] += attack_defense * (
            math.log(self._positive(home.get("attack")))
            - math.log(self._positive(away.get("defense")))
        )
        logits[1] += attack_defense * (
            math.log(self._positive(away.get("attack")))
            - math.log(self._positive(home.get("defense")))
        )

        home_rest = self._number(context.get("home_rest_days"), 0.0)
        away_rest = self._number(context.get("away_rest_days"), 0.0)
        rest_difference = home_rest - away_rest
        rest_effect = self._coefficients.get("rest_days", 0.0) * rest_difference
        if math.isfinite(rest_effect):
            logits += np.array([rest_effect, -rest_effect])

        weather = self._mapping(context.get("weather"))
        common_effect = 0.0
        for feature in ("tempo", "pace"):
            common_effect += self._coefficients.get(feature, 0.0) * math.log(
                self._positive(context.get(feature))
            )

        for feature in ("wind_speed", "temp"):
            observation = self._number(
                context.get(feature, weather.get(feature)), 0.0
            )
            reference = self._number(context.get("baseline_" + feature), observation)
            common_effect += self._coefficients.get(feature, 0.0) * (
                observation - reference
            )

        dome = context.get("is_dome", weather.get("is_dome"))
        if isinstance(dome, (bool, np.bool_)):
            common_effect += self._coefficients.get("is_dome", 0.0) * float(dome)
        if math.isfinite(common_effect):
            logits += common_effect

        for index, key in enumerate(
            ("home_serve_point_win", "away_serve_point_win")
        ):
            probability = self._number(context.get(key), float("nan"))
            if 0.0 < probability < 1.0:
                logits[index] = math.log(probability) - math.log1p(-probability)

        return np.where(np.isfinite(logits), logits, self._baseline_logits)

    def predict_distribution(
        self, game_context: Dict[str, Any]
    ) -> DiscreteDistribution:
        context = self._mapping(game_context)
        first_server = context.get("first_server")
        if isinstance(first_server, str) and first_server.lower() == "home":
            first_home_probability = 1.0
        elif isinstance(first_server, str) and first_server.lower() == "away":
            first_home_probability = 0.0
        else:
            first_home_probability = 0.5

        logits = self._serve_logits(context)
        scores = np.zeros((8, 8), dtype=float)

        for offset, weight in zip(self._offsets, self._weights):
            probabilities = expit(logits + offset)
            scores += float(weight) * self._score_matrix(
                float(probabilities[0]),
                float(probabilities[1]),
                first_home_probability,
            )

        mass = float(scores.sum())
        if (
            not np.all(np.isfinite(scores))
            or np.any(scores < 0.0)
            or not math.isfinite(mass)
            or mass <= 0.0
        ):
            raise RuntimeError("Internal first-set probability conservation failure.")

        # Floating-point normalization only; no probability or odds clamps.
        scores /= mass
        return DiscreteDistribution.from_scores(scores)

    @classmethod
    def empirical_moment_diagnostics(cls) -> Dict[str, Any]:
        mean_margin = cls.HOME_ANCHOR - cls.AWAY_ANCHOR
        mean_total = cls.HOME_ANCHOR + cls.AWAY_ANCHOR
        interpreted_variance = cls.REPORTED_DISPERSION * abs(mean_margin)
        interpreted_second_moment = interpreted_variance + mean_margin**2
        second_moment_upper_bound = 66.0 - 5.0 * mean_total
        return {
            "segment": cls.SEGMENT,
            "mean_margin": mean_margin,
            "mean_total": mean_total,
            "reported_dispersion_index": cls.REPORTED_DISPERSION,
            "reported_skewness": cls.REPORTED_SKEWNESS,
            "variance_if_index_is_margin_variance_over_abs_mean": interpreted_variance,
            "implied_margin_second_moment": interpreted_second_moment,
            "legal_margin_second_moment_upper_bound": second_moment_upper_bound,
            "margin_dispersion_interpretation_is_feasible": (
                interpreted_second_moment <= second_moment_upper_bound
            ),
            "out_of_sample_skill_verified": False,
            "latency_verified_in_target_runtime": False,
        }