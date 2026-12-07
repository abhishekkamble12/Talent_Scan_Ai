from evals.run_evals import run_evals


def test_golden_eval_metrics_valid():
    report = run_evals()
    assert report["dataset_size"] == 10
    assert len(report["results"]) == 3
    for row in report["results"]:
        assert 0.0 <= row["precision"] <= 1.0
        assert 0.0 <= row["recall"] <= 1.0
        assert 0.0 <= row["f1"] <= 1.0
        assert row["faithfulness_rate"] == 1.0
        assert row["cost_per_1k_usd"] > 0
    assert report["best_f1"] >= 0.8
