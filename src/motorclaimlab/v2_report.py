"""Render the v2 policy-proxy study from aggregate fields only."""

from html import escape
from pathlib import Path

from .v2_bundle import write_bytes

LIMITATION = (
    "Historical policy-occurrence proxy. Scores use realized exposure and a Poisson assumption. "
    "Costs are scenario units. The study provides no high-value claim, monetary savings, "
    "or operational decision evidence."
)


def _value(value):
    if value is None:
        return "Unavailable"
    if isinstance(value, float):
        return f"{value:.8g}"
    return str(value)


def _interval(value):
    if value is None or value["ci_lower"] is None:
        return "Unavailable" if value is None else value["reason"]
    if value["reason"] == "STRUCTURAL_ZERO":
        return "[0, 0] (structural)"
    return f"[{_value(value['ci_lower'])}, {_value(value['ci_upper'])}]"


def _tables(results):
    yield (
        "Cost matrix by scenario (per contract)",
        ("Scenario", "Unit", "TN", "FP", "FN", "TP"),
        [
            (s["id"], s["cost_unit"], s["tn"], s["fp"], s["fn"], s["tp"])
            for s in results["scenarios"]
        ],
    )
    for partition, models in results["metrics"].items():
        yield (
            f"{partition.title()} frequency and occurrence metrics",
            (
                "Model",
                "Policies",
                "Exposure years",
                "Poisson deviance (weighted)",
                "MAE (weighted)",
                "Positive policies",
                "ROC-AUC",
                "AP",
                "Brier",
            ),
            [
                (
                    model,
                    row["rows"],
                    row["exposure"],
                    row["mean_poisson_deviance"],
                    row["weighted_mae"],
                    row["occurrence"]["positives"],
                    row["occurrence"]["roc_auc_reason"] or row["occurrence"]["roc_auc"],
                    row["occurrence"]["average_precision_reason"]
                    or row["occurrence"]["average_precision"],
                    row["occurrence"]["brier"],
                )
                for model, row in models.items()
            ],
        )
        yield (
            f"{partition.title()} occurrence calibration (fixed probability bins)",
            ("Model", "Score range", "Policies", "Observed rate", "Mean score"),
            [
                (
                    model,
                    f"{cell['lower']:.1f}–{cell['upper']:.1f}",
                    cell["rows"],
                    cell["observed_rate"],
                    cell["mean_score"],
                )
                for model, row in models.items()
                for cell in row["occurrence"]["calibration"]
                if cell["rows"]
            ],
        )

    rows = []
    for row in results["comparisons"]:
        policy = row["policy"]
        metrics = row["evaluation"]
        prefix = (row["partition"], row["model"], row["scenario"], row["strategy"])
        if metrics is None:
            rows.append((*prefix, row["reason"], *(None,) * 10))
            continue
        rule = policy["kind"]
        if rule == "THRESHOLD":
            rule = f"p ≥ {policy['threshold']!r}"
        rows.append(
            (
                *prefix,
                rule,
                f"{metrics['tn']}/{metrics['fp']}/{metrics['fn']}/{metrics['tp']}",
                metrics["review_count"],
                f"{100 * metrics['review_rate']:.2f}%",
                row["max_reviews"],
                "Exceeded" if metrics["capacity_breach"] else "Within",
                metrics["total_cost"],
                row["cost_per_100_exposure_years"],
                metrics["f1_reason"] or metrics["f1"],
                row["cost_difference_interval"]["point"]
                if row["cost_difference_interval"]
                else None,
                _interval(row["cost_difference_interval"]),
            )
        )
    yield (
        "Policy comparison (F1 and confusion counts use one vote per contract)",
        (
            "Split",
            "Model",
            "Scenario",
            "Policy",
            "Rule",
            "TN/FP/FN/TP",
            "Reviews",
            "Review share",
            "Review limit",
            "Capacity",
            "Total cost",
            "Cost / 100 exposure years",
            "F1",
            "Δ cost vs 0.5 / 100 years",
            "Paired 95% interval (test)",
        ),
        rows,
    )


def render_study(results: dict, output_dir: Path) -> None:
    """Write the offline HTML and Markdown comparisons into a fresh bundle."""
    title = "MotorClaimLab v2 policy costs"
    summary = (
        f"Selected frequency model: {results['selected_model']}. "
        f"Validation decision SHA-256: {results['decision_digest']}."
    )
    method = (
        "Lower costs are preferable under the stated scenario. Both partitions use the locked "
        "policy. The theoretical threshold assumes calibrated probabilities. Test intervals "
        "resample the same contracts for each policy and condition on the frozen fits and rules."
    )
    html = [
        '<!doctype html><html lang="en"><head><meta charset="utf-8">',
        '<meta name="viewport" content="width=device-width,initial-scale=1">',
        '<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; '
        "style-src 'unsafe-inline'\">",
        f"<title>{title}</title>",
        "<style>body{font:1rem/1.5 system-ui;margin:1.5rem;color:#182234}"
        "p{max-width:75ch;overflow-wrap:anywhere}.scroll{overflow:auto}"
        "table{border-collapse:collapse;text-align:left}caption{text-align:left;font-weight:700}"
        "td,th{padding:.4rem;border-bottom:1px solid #a5b2bf}</style></head><body><main>",
        f"<h1>{title}</h1><p>{escape(summary)}</p><p>{escape(LIMITATION)}</p><p>{escape(method)}</p>",
    ]
    markdown = [f"# {title}", "", summary, "", LIMITATION, "", method, ""]

    escapes = str.maketrans({char: "\\" + char for char in "\\|[]`"})

    def md_row(row):
        cells = [escape(_value(value)).translate(escapes) for value in row]
        return "| " + " | ".join(cells) + " |"

    for caption, headers, rows in _tables(results):
        markdown.extend([f"## {caption}", "", md_row(headers), md_row(["---"] * len(headers))])
        markdown.extend(md_row(row) for row in rows)
        markdown.append("")
        html.append(f'<div class="scroll"><table><caption>{escape(caption)}</caption><thead><tr>')
        html.extend(f'<th scope="col">{escape(header)}</th>' for header in headers)
        html.append("</tr></thead><tbody>")
        for row in rows:
            html.append(
                "<tr>" + "".join(f"<td>{escape(_value(value))}</td>" for value in row) + "</tr>"
            )
        html.append("</tbody></table></div>")
    html.append("</main></body></html>\n")
    write_bytes(output_dir / "report.html", "\n".join(html).encode("utf-8"))
    write_bytes(output_dir / "report.md", "\n".join(markdown).encode("utf-8"))
