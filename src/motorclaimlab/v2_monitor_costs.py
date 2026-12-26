"""Descriptive severity aggregates for a frozen study, independent of the gate."""

import numpy as np

from .decision import CostMatrix
from .v2_study import CONFIG_VERSION, _parse_config


def review_load(study, scores) -> dict:
    """Count every selected score, including ties, without consulting outcomes."""
    plan = _parse_config(
        {
            "schema_version": CONFIG_VERSION,
            "track": "policy_proxy",
            "seed": study.decision["seed"],
            "capacity": study.decision["capacity"],
            "scenarios": study.decision["scenarios"],
        }
    )
    rows = len(scores)
    policy = study.policy
    if policy.kind == "THRESHOLD":
        reviews = int(np.count_nonzero(scores >= policy.threshold))
    else:
        reviews = rows if policy.kind == "ALL" else 0
    limit = plan.review_limit(rows) if plan.capacity is not None else None
    excess = max(0, reviews - limit) if limit is not None else None
    status = "UNLIMITED" if limit is None else "OVER_LIMIT" if excess else "WITHIN_LIMIT"
    return {"rows": rows, "reviews": reviews, "limit": limit, "excess": excess, "status": status}


def cost_breakdown(costs: CostMatrix, reference: dict[str, int], current: dict[str, int]) -> dict:
    """Keep per-1,000 differences additive with a shared integer denominator."""
    before, after = sum(reference.values()), sum(current.values())
    cells = {}
    for name in ("tn", "fp", "fn", "tp"):
        unit = getattr(costs, name)
        reference_cost = reference[name] * unit
        current_cost = current[name] * unit
        cells[name] = {
            "unit_cost": unit,
            "reference_count": reference[name],
            "current_count": current[name],
            "reference_cost": reference_cost,
            "current_cost": current_cost,
            "delta_numerator": 1000 * (current_cost * before - reference_cost * after),
        }
    return {
        "reference_rows": before,
        "current_rows": after,
        "delta_denominator": before * after,
        "cells": cells,
        "totals": {
            field: sum(cell[field] for cell in cells.values())
            for field in ("reference_cost", "current_cost", "delta_numerator")
        },
    }
