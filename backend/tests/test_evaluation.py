from app.evaluation import summarize


def test_labeled_denominators():
    result = summarize([{"correct": True, "resolved": True, "escalated": False, "latency_ms": 100},
                        {"correct": False, "expected_escalation": False, "escalated": True, "latency_ms": 200},
                        {"resolved": True, "expected_escalation": True, "escalated": True}])
    assert result["business_accuracy"]["rate"] == 0.5
    assert result["incorrect_escalation"]["rate"] == 0.5
    assert result["automatic_resolution"]["rate"] == 0.5
    assert result["unconfirmed"] == 1 and result["p95_ms"] == 200
    assert summarize([])["top3_sku"]["rate"] is None


def test_release_gate_blocks_missing_mandatory_escalation_and_unlabeled_samples(tmp_path):
    import json
    from click.testing import CliRunner
    from app.evaluation import evaluate_support

    file = tmp_path / "labels.json"
    row = {"scenario": "after_sale", "correct": True, "expected_escalation": True, "escalated": False,
           "latency_ms": 100, "critical": True}
    file.write_text(json.dumps([row]), encoding="utf-8")
    response = CliRunner().invoke(evaluate_support, [str(file), "--gate"])
    report = json.loads(response.output)
    assert response.exit_code == 1 and not report["release_gate"]["passed"]
    assert report["missed_escalation"]["rate"] == 1
    assert report["repeat_contact"]["rate"] is None


def test_release_gate_passes_covered_labels_and_rejects_duplicate_samples():
    from app.evaluation import release_gate
    scenarios = ("product", "tracking", "policy", "multi_intent", "after_sale", "handoff", "failure_recovery", "access_control")
    rows = []
    for scenario in scenarios:
        for number in range(4):
            escalated = number % 2 == 0
            rows.append({"sample_id": f"{scenario}-{number}", "scenario": scenario, "correct": True,
                         "expected_escalation": escalated, "escalated": escalated, "critical": escalated,
                         "latency_ms": 100, "human_first_response_ms": 200 if escalated else None,
                         "repeat_contact": False})
    assert release_gate(rows, summarize(rows))["passed"]
    rows[1]["sample_id"] = rows[0]["sample_id"]
    assert not release_gate(rows, summarize(rows))["checks"]["unique_samples"]["passed"]
