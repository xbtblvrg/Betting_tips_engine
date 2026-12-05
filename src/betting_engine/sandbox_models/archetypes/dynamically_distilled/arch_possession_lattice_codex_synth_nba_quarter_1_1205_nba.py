from typing import Any, Dict, Optional, Tuple
import math

import numpy as np
from scipy.optimize import brentq
from scipy.special import logsumexp

from betting_engine.sandbox_models.base import BaseCandidateModel, DiscreteDistribution, build_universal_score_lattice


class codex_synth_nba_quarter_1_1205_053159(BaseCandidateModel):
    """
    Deterministic shared-possession NBA first-quarter score model.

    Conditional on a shared possession count N, the teams' possession outcomes
    are independent categorical variables. Their joint probability-generating
    function is

        G(z, w) = G_N(g_home(z) * g_away(w)).

    Consequently,

        E[S_i] = E[N] * E[X_i]
        Var(S_i) = E[N] * Var(X_i) + Var(N) * E[X_i]**2
        Cov(S_home, S_away) = Var(N) * E[X_home] * E[X_away].

    Explicit home_expected / away_expected values are quarter-point forecasts
    and are not multiplied by pace again. Otherwise, baseline means are adjusted
    using possession exposure and dimensionless attack/defense multipliers.

    Optional inputs
    ---------------
    home_pace, away_pace:
        Possessions per regulation game. Nested home/away "pace" also works.
    q1_pace_ratio:
        Quarter-specific pace exposure relative to one quarter of full-game
        pace. This must be estimated externally if different from one.
    possession_dispersion:
        Var(N) / E[N], at least one, or use possession_shape for NB shape.
        The default is the Poisson limit, without invented NB calibration.
    home / away:
        Dictionaries with dimensionless "attack" and "defense" multipliers.
        A defense multiplier above one means more points conceded.
    home_possession_probabilities / away_possession_probabilities:
        Nonnegative probabilities indexed by points scored per possession.
        These are exponentially tilted to the required points-per-possession.
    rest_log_effect:
        Optional, externally estimated log-mean effect per rest day.
    expected_includes_rest:
        Defaults to True, preventing duplicate adjustment of explicit forecasts.

    Identification and evaluation
    -----------------------------
    The supplied 7.764 dispersion index and 0.110 skewness describe pooled
    wagers, not an identified conditional score distribution. They cannot
    identify possession dispersion, outcome probabilities, or line-regime
    effects. Applying them directly to team scores would fabricate calibration.

    This candidate therefore starts with valid mechanics-based defaults.
    It does not claim that aggregate summaries identify predictive parameters,
    eliminate calibration error, establish positive ROI, or establish closing
    Brier improvement. Those properties require chronological game-level
    validation with settlement rules and contemporaneous forecasts.

    Market prices and lines are deliberately excluded from score generation.
    No market-probability blend or outcome-specific residual subtraction is
    applied. Complementary contracts inherit the same joint score distribution.

    The numerical lattice uses a configurable allocation budget and certified
    Chernoff bounds for wraparound probability. Allocation limits are numerical
    safeguards, not forecast-probability clamps. Exceptional contexts exceeding
    that budget fall back to the documented baseline model.
    """

    EMPIRICAL_DIAGNOSTICS = (
        ("settled_wagers", 299),
        ("pooled_dispersion_index", 7.764),
        ("pooled_skewness", 0.110),
        ("mean_calibration_residual", -0.2106),
        ("disagreement_residual_correlation", -0.4926),
    )

    def __init__(
        self,
        model_id: str = "codex_synth_nba_quarter_1_1205_053159",
        version: str = "1.0.0",
        league: str = "NBA",
        scope: str = "quarter_1",
        family: str = "american_derivatives",
        *,
        baseline_home: float = 28.0,
        baseline_away: float = 27.0,
        baseline_pace: float = 100.0,
        q1_pace_ratio: float = 1.0,
        possession_shape: Optional[float] = None,
        rest_log_effect: float = 0.0,
        numerical_tolerance: Optional[float] = None,
        max_lattice_size: int = 256,
    ):
        super().__init__(
            model_id=model_id,
            version=version,
            league=league,
            scope=scope,
            family=family,
        )
        self.baseline_home = self._positive(baseline_home, 28.0)
        self.baseline_away = self._positive(baseline_away, 27.0)
        self.baseline_pace = self._positive(baseline_pace, 100.0)
        self.q1_pace_ratio = self._positive(q1_pace_ratio, 1.0)
        self.possession_shape = self._optional_positive(possession_shape)
        self.rest_log_effect = self._finite(rest_log_effect, 0.0)

        default_tolerance = math.sqrt(np.finfo(float).eps)
        tolerance = self._positive(numerical_tolerance, default_tolerance)
        self.numerical_tolerance = (
            tolerance if tolerance < 1.0 else default_tolerance
        )

        budget = self._positive(max_lattice_size, 256.0)
        self.max_lattice_size = 1 << int(math.floor(math.log2(budget)))
        if self.max_lattice_size < 128:
            raise ValueError("max_lattice_size must permit a 128-point lattice.")

        # A quarter lasts 12 minutes in a 48-minute regulation NBA game.
        self._quarter_fraction = 12.0 / 48.0
        self._baseline_possessions = (
            self.baseline_pace * self._quarter_fraction
        )
        self._default_base = np.ones(4, dtype=float) / 4.0

    @staticmethod
    def _finite(value: Any, default: float) -> float:
        if isinstance(value, (bool, np.bool_)):
            return default
        try:
            number = float(value)
        except (TypeError, ValueError, OverflowError):
            return default
        return number if math.isfinite(number) else default

    @classmethod
    def _positive(cls, value: Any, default: float) -> float:
        number = cls._finite(value, default)
        return number if number > 0.0 else default

    @classmethod
    def _optional_positive(cls, value: Any) -> Optional[float]:
        number = cls._finite(value, math.nan)
        return number if math.isfinite(number) and number > 0.0 else None

    @staticmethod
    def _mapping(value: Any) -> Dict[str, Any]:
        return value if isinstance(value, dict) else {}

    def _base_probabilities(self, value: Any) -> np.ndarray:
        if value is None:
            return self._default_base
        try:
            probabilities = np.asarray(value, dtype=float)
        except (TypeError, ValueError, OverflowError):
            return self._default_base

        if (
            probabilities.ndim != 1
            or probabilities.size < 2
            or probabilities.size >= self.max_lattice_size
            or not np.all(np.isfinite(probabilities))
            or np.any(probabilities < 0.0)
            or not np.any(probabilities > 0.0)
        ):
            return self._default_base

        # Scaling first prevents overflow when normalizing valid weights.
        probabilities = probabilities / probabilities.max()
        return probabilities / probabilities.sum()

    @staticmethod
    def _tilt(base: np.ndarray, target_mean: float) -> np.ndarray:
        """Minimum-relative-entropy adjustment subject to a mean constraint."""
        support = np.flatnonzero(base > 0.0)
        lower = float(support[0])
        upper = float(support[-1])

        if target_mean < lower or target_mean > upper:
            raise ArithmeticError("PPP target lies outside possession support.")

        if target_mean == lower or target_mean == upper:
            result = np.zeros_like(base)
            result[int(target_mean)] = 1.0
            return result

        points = support.astype(float)
        log_weights = np.log(base[support])

        def probabilities_at(parameter: float) -> np.ndarray:
            logits = log_weights + parameter * points
            return np.exp(logits - logsumexp(logits))

        def residual(parameter: float) -> float:
            return float(probabilities_at(parameter) @ points) - target_mean

        left, right = -1.0, 1.0
        while residual(left) > 0.0:
            left *= 2.0
        while residual(right) < 0.0:
            right *= 2.0

        parameter = brentq(residual, left, right)
        result = np.zeros_like(base)
        result[support] = probabilities_at(parameter)
        return result / result.sum()

    def _parameters(
        self, context: Dict[str, Any]
    ) -> Tuple[float, Optional[float], np.ndarray, np.ndarray]:
        home = self._mapping(context.get("home"))
        away = self._mapping(context.get("away"))

        home_pace = self._positive(
            context.get("home_pace", home.get("pace")), self.baseline_pace
        )
        away_pace = self._positive(
            context.get("away_pace", away.get("pace")), self.baseline_pace
        )
        pace_ratio = self._positive(
            context.get("q1_pace_ratio"), self.q1_pace_ratio
        )
        possessions = (
            (home_pace / 2.0 + away_pace / 2.0)
            * self._quarter_fraction
            * pace_ratio
        )
        if not math.isfinite(possessions) or possessions <= 0.0:
            raise ArithmeticError("Invalid possession exposure.")

        exposure = possessions / self._baseline_possessions
        baseline_home = self._positive(
            context.get("baseline_home"), self.baseline_home
        )
        baseline_away = self._positive(
            context.get("baseline_away"), self.baseline_away
        )

        home_default = (
            baseline_home
            * exposure
            * self._positive(home.get("attack"), 1.0)
            * self._positive(away.get("defense"), 1.0)
        )
        away_default = (
            baseline_away
            * exposure
            * self._positive(away.get("attack"), 1.0)
            * self._positive(home.get("defense"), 1.0)
        )

        explicit_home = self._optional_positive(context.get("home_expected"))
        explicit_away = self._optional_positive(context.get("away_expected"))
        home_mean = explicit_home if explicit_home is not None else home_default
        away_mean = explicit_away if explicit_away is not None else away_default

        rest_effect = self._finite(
            context.get("rest_log_effect"), self.rest_log_effect
        )
        if rest_effect != 0.0:
            home_rest = self._finite(context.get("home_rest_days"), 0.0)
            away_rest = self._finite(context.get("away_rest_days"), 0.0)
            # Centering identifies a relative-rest effect without silently
            # altering the unconditional league scoring baseline.
            rest_difference = (home_rest - away_rest) / 2.0
            includes_rest = context.get("expected_includes_rest", True)
            if explicit_home is None or includes_rest is False:
                home_mean *= math.exp(rest_effect * rest_difference)
            if explicit_away is None or includes_rest is False:
                away_mean *= math.exp(-rest_effect * rest_difference)

        if (
            not math.isfinite(home_mean)
            or not math.isfinite(away_mean)
            or home_mean <= 0.0
            or away_mean <= 0.0
        ):
            raise ArithmeticError("Invalid conditional score mean.")

        shape = self._optional_positive(context.get("possession_shape"))
        if shape is None:
            dispersion = self._finite(
                context.get("possession_dispersion"), math.nan
            )
            if math.isfinite(dispersion) and dispersion >= 1.0:
                shape = (
                    possessions / (dispersion - 1.0)
                    if dispersion > 1.0
                    else None
                )
            else:
                shape = self.possession_shape

        home_base = self._base_probabilities(
            context.get("home_possession_probabilities")
        )
        away_base = self._base_probabilities(
            context.get("away_possession_probabilities")
        )
        home_probabilities = self._tilt(home_base, home_mean / possessions)
        away_probabilities = self._tilt(away_base, away_mean / possessions)
        return possessions, shape, home_probabilities, away_probabilities

    @staticmethod
    def _log_tail_bound(
        size: int,
        possessions: float,
        shape: Optional[float],
        probabilities: np.ndarray,
    ) -> float:
        """
        Chernoff bound on P(score >= size).

        Any positive admissible exponential parameter produces a valid bound;
        optimization affects lattice efficiency, not bound validity.
        """
        support = np.flatnonzero(probabilities > 0.0).astype(float)
        weights = probabilities[probabilities > 0.0]
        if support[-1] == 0.0:
            return -math.inf

        mean = possessions * float(weights @ support)
        if size <= mean:
            return 0.0

        log_weights = np.log(weights)

        def log_mgf_x(theta: float) -> float:
            return float(logsumexp(log_weights + theta * support))

        if shape is None:
            upper = math.log1p(size / possessions) / support[-1]
        else:
            log_limit = math.log1p(shape / possessions)
            boundary = brentq(
                lambda theta: log_mgf_x(theta) - log_limit,
                0.0,
                log_limit / support[-1] + log_limit / support[weights > 0][-1]
                + 1.0,
            )
            upper = boundary / 2.0

        def bound(theta: float) -> float:
            increment = math.expm1(log_mgf_x(theta))
            if shape is None:
                log_mgf_score = possessions * increment
            else:
                fraction = possessions * increment / shape
                if fraction >= 1.0:
                    return math.inf
                log_mgf_score = -shape * math.log1p(-fraction)
            return log_mgf_score - theta * size

        # A valid, inexpensive certificate; no numerical minimizer is needed.
        return min(bound(upper), bound(upper / 2.0))

    def _score_matrix(
        self,
        possessions: float,
        shape: Optional[float],
        home_probabilities: np.ndarray,
        away_probabilities: np.ndarray,
    ) -> np.ndarray:
        minimum = max(home_probabilities.size, away_probabilities.size)
        size = 1 << (minimum - 1).bit_length()
        log_tolerance = math.log(self.numerical_tolerance / 2.0)

        while size <= self.max_lattice_size:
            home_bound = self._log_tail_bound(
                size, possessions, shape, home_probabilities
            )
            away_bound = self._log_tail_bound(
                size, possessions, shape, away_probabilities
            )
            if max(home_bound, away_bound) <= log_tolerance:
                break
            size *= 2

        if size > self.max_lattice_size:
            raise ArithmeticError("Context exceeds numerical lattice budget.")

        home_pgf = np.fft.fft(home_probabilities, n=size)
        away_pgf = np.fft.fft(away_probabilities, n=size)
        possession_pgf = home_pgf[:, None] * away_pgf[None, :]

        if shape is None:
            joint_pgf = np.exp(possessions * (possession_pgf - 1.0))
        else:
            joint_pgf = np.exp(
                -shape
                * np.log1p(
                    -(possessions / shape) * (possession_pgf - 1.0)
                )
            )

        scores = np.fft.ifft2(joint_pgf).real
        if not np.all(np.isfinite(scores)):
            raise ArithmeticError("Nonfinite score probabilities.")

        # Fourier inversion may produce negative machine-roundoff artifacts.
        # This is numerical cleanup, not clipping of forecast probabilities.
        roundoff = np.finfo(float).eps * size
        if float(scores.min()) < -roundoff:
            raise ArithmeticError("Fourier inversion exceeded roundoff budget.")

        np.maximum(scores, 0.0, out=scores)
        total = float(scores.sum())
        if not math.isfinite(total) or total <= 0.0:
            raise ArithmeticError("Invalid score probability mass.")
        scores /= total
        return scores

    def predict_distribution(
        self, game_context: Dict[str, Any]
    ) -> DiscreteDistribution:
        context = self._mapping(game_context)
        try:
            parameters = self._parameters(context)
            matrix = self._score_matrix(*parameters)
        except (ArithmeticError, OverflowError, FloatingPointError):
            # A deterministic, market-independent fallback for malformed or
            # computationally unrepresentable optional context.
            possessions = 100.0 * self._quarter_fraction
            home = self._tilt(self._default_base, 28.0 / possessions)
            away = self._tilt(self._default_base, 27.0 / possessions)
            matrix = self._score_matrix(possessions, None, home, away)

        rows, columns = np.nonzero(matrix)
        scores = {
            (int(home_score), int(away_score)): float(probability)
            for home_score, away_score, probability in zip(
                rows, columns, matrix[rows, columns]
            )
        }
        return DiscreteDistribution.from_scores(scores)