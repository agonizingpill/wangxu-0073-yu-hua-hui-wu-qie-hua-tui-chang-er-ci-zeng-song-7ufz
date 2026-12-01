"""Fit a survival curve without treating still-presentable flowers as failures."""
from hashlib import sha256
import json
import math

import numpy as np
from scipy.optimize import minimize
from core.errors import DomainError


def fit_curve(rows):
    """Fit the two-parameter Weibull (right-censored likelihood) for one condition."""
    time = np.array([r["duration_hours"] for r in rows], dtype=float)
    failures = np.array([r["lost_display"] for r in rows], dtype=bool)
    failure_count = int(failures.sum())
    censored = len(rows) - failure_count
    if len(rows) < 8 or failure_count < 4 or censored < 2:
        raise DomainError(
            409,
            "Appearance curve needs at least 8 samples, 4 observed losses and "
            "2 right-censored usable observations",
        )

    def neglog(params):
        log_shape, log_scale = params
        shape = np.exp(log_shape)
        rel = np.log(time) - log_scale
        return float(np.exp(shape * rel).sum() - (log_shape - log_scale + (shape - 1) * rel[failures]).sum())

    result = minimize(neglog, [math.log(2), math.log(np.median(time))],
                      method="L-BFGS-B", bounds=[(-2, 2.5), (math.log(.1), math.log(1000))])
    if not result.success:
        raise DomainError(409, "Appearance observations do not support a stable lifetime fit")
    shape, scale = map(float, np.exp(result.x))
    digest = sha256(json.dumps(rows, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    return {"shape": shape, "scale": scale, "censored": censored,
            "failure_count": failure_count, "trial_count": len(rows), "digest": digest}


def hazard_increment(curve, age_start_hours, age_end_hours):
    """Cumulative Weibull hazard added between two exit-age coordinates."""
    shape, scale = curve["shape"], curve["scale"]
    start = max(0.0, float(age_start_hours))
    end = max(start, float(age_end_hours))
    return (end / scale) ** shape - (start / scale) ** shape


def segment_chance(curve, assessed_hours, display_hours):
    """Conditional probability of staying displayable across one age segment."""
    return math.exp(-hazard_increment(curve, assessed_hours, display_hours))


def remaining(rows, assessed_hours, display_hours):
    curve = fit_curve(rows)
    difference = hazard_increment(curve, assessed_hours, display_hours)
    chance = math.exp(-difference)
    return curve["shape"], curve["scale"], chance, curve["censored"], curve["digest"]
