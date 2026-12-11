import json
from math import ceil
from pathlib import Path

import click


def summarize(rows):
    def ratio(numerator, denominator):
        return {"count": numerator, "total": denominator, "rate": numerator / denominator if denominator else None}

    labeled = [row for row in rows if isinstance(row.get("correct"), bool)]
    escalated = [row for row in rows if row.get("escalated") is True and isinstance(row.get("expected_escalation"), bool)]
    resolved = [row for row in rows if isinstance(row.get("resolved"), bool)]
    latencies = sorted(row["latency_ms"] for row in rows if row.get("latency_ms") is not None)
    images = [row for row in rows if row.get("expected_sku")]
    return {"business_accuracy": ratio(sum(row["correct"] for row in labeled), len(labeled)),
            "incorrect_escalation": ratio(sum(not row["expected_escalation"] for row in escalated), len(escalated)),
            "automatic_resolution": ratio(sum(row["resolved"] and not row["escalated"] for row in resolved), len(resolved)),
            "unconfirmed": len(rows) - len(resolved),
            "p95_ms": latencies[ceil(0.95 * len(latencies)) - 1] if latencies else None,
            "top3_sku": ratio(sum(row["expected_sku"] in row.get("skus", [])[:3] for row in images), len(images))}


@click.command("evaluate-support")
@click.argument("labels", type=click.Path(exists=True, dir_okay=False, path_type=Path))
def evaluate_support(labels):
    """Summarize a JSON array of labeled support runs."""
    click.echo(json.dumps(summarize(json.loads(labels.read_text(encoding="utf-8-sig"))), indent=2))
