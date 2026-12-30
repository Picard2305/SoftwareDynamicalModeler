from runs.audit_queue_workload_smoke import audit_workload_run


def test_audit_preserves_raw_files_and_checks_grid(tmp_path, monkeypatch):
    source = tmp_path / "source"
    source.mkdir()
    (source / "raw.txt").write_text("original", encoding="utf-8")
    samples = [{"grid_index": k, "ambiguous": False, "waiting_depth": 2,
                "active_jobs": 1, "unfinished_backlog": 3} for k in range(91)]
    monkeypatch.setattr("runs.audit_queue_workload_smoke.assess_workload_run", lambda _: {
        "clock_mapping_status": "mapped", "event_stream_completeness": "complete",
        "initial_state": samples[0], "scored_samples": samples[1:],
        "queue_reconstruction_eligible": True, "primary_prediction_eligible": False,
        "prediction_analysis_performed": False,
        "offer_acceptance_shared_grid_comparison_performed": False,
    })
    audit = audit_workload_run(source)
    assert audit["raw_artifacts_unchanged"] is True
    assert audit["checks"]["grid_indices_complete"] is True
    assert audit["checks"]["state_conservation"] is True
    assert audit["scored_sample_count"] == 90
    assert (source / "raw.txt").read_text(encoding="utf-8") == "original"
