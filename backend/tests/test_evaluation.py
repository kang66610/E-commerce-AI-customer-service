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
