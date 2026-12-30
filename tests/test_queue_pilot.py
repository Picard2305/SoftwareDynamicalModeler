import json
import os
import subprocess
import sys

import pytest


def command(*args, check=True):
    return subprocess.run(
        [sys.executable, "-B", "-m", *map(str, args)], capture_output=True,
        text=True, check=check, timeout=120,
    )


@pytest.fixture(scope="module")
def direct_capture(tmp_path_factory):
    directory = tmp_path_factory.mktemp("queue-pilot") / "capture"
    completed = command("pilot.queue_run", "--out", directory, check=False)
    assert completed.returncode == 0, completed.stdout + completed.stderr
    return directory


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def test_healthy_report_capture(direct_capture):
    results = {row["scenario"]: row for row in read(direct_capture / "results.json")}
    healthy = results["healthy"]
    assert (healthy["eligible"], healthy["success"], healthy["verdict"]) == (24, 24, "pass")
    for name in ("higher_rate_one", "higher_rate_four"):
        assert (results[name]["eligible"], results[name]["success"]) == (120, 120)
    audit = read(direct_capture / "audit.json")
    assert all(row["report_contents_verified"] for row in audit["scenarios"])


def test_fault_schedules(direct_capture):
    rows = {row["scenario"]: row for row in read(direct_capture / "results.json")}
    slowdown = rows["slowdown_retry"]
    assert (slowdown["success"], slowdown["late"], slowdown["verdict"]) == (16, 8, "fail")
    observations = [row for row in slowdown["diagnostics"] if row["diagnostic"] == "queue_state"]
    assert observations[-1]["backlog"] == 0
    assert max(row["backlog"] for row in observations) >= 8
    assert any(row["diagnostic"] == "retry" for row in slowdown["diagnostics"])
    assert rows["crash_redelivery"]["success"] == 24
    assert any(row["diagnostic"] == "recovered_committed_report"
               for row in rows["crash_redelivery"]["diagnostics"])
    assert rows["redrive"]["late"] == 8
    assert any(len(history) == 2 for history in rows["redrive"]["terminal_evidence"].values())
    assert rows["confirmed_pending"]["missing"] == 8
    assert rows["lost_outcomes"]["verdict"] == "insufficient_evidence"
    assert rows["lost_outcomes"]["coverage_percent"] == pytest.approx(200 / 3)


def test_queue_cli_and_audit(direct_capture):
    for action in ("validate", "evaluate", "replay", "audit"):
        result = json.loads(command("pilot.evaluate", action, direct_capture).stdout)
        if action == "replay":
            assert all(result.values())
        if action == "audit":
            assert result["passes"]
            assert result["scorecard"]["false_passes"] == 0


def test_audit_detects_disagreement(direct_capture, tmp_path):
    import shutil

    damaged = tmp_path / "damaged"
    shutil.copytree(direct_capture, damaged)
    path = damaged / "business-validation.json"
    business = read(path)
    business["healthy"]["reports"][0]["body"] = "{}"
    path.write_text(json.dumps(business), encoding="utf-8")
    result = command("pilot.evaluate", "audit", damaged, check=False)
    assert result.returncode != 0
    assert not json.loads(result.stdout)["passes"]


def test_collector_capture_and_recovery(tmp_path):
    collector = os.environ.get("QUEUE_PILOT_COLLECTOR")
    if not collector:
        pytest.skip("Set QUEUE_PILOT_COLLECTOR to the local Collector executable")
    directory = tmp_path / "capture"
    result = command("pilot.queue_run", "--out", directory, "--collector", collector,
                     "--collection-suite", check=False)
    assert result.returncode == 0, result.stdout + result.stderr
    rows = {row["scenario"]: row for row in read(directory / "results.json")}
    assert rows["collector_control"]["success"] == rows["collector_recovery"]["success"] == 24
    late = rows["collector_post_cutoff"]
    assert late["verdict"] == "insufficient_evidence"
    assert late["finality"] == "final"
    cutoff = read(directory / "at-cutoff" / "results.json")[0]
    assert cutoff == late
    run = read(directory / "run.json")
    for name in ("collector_recovery", "collector_post_cutoff"):
        evidence = run["collection_faults"][name]
        assert evidence["stopped"]["offline_ns"] < evidence["failed_export_ns"]
        assert evidence["failed_export_ns"] < evidence["restarted"]["ready_ns"]
        assert evidence["restarted"]["ready_ns"] <= evidence["recovered_ns"]
    assert run["collection_faults"]["collector_post_cutoff"]["recovered_ns"] > late["cutoff_unix_ns"]
    assert all(read(directory / "replay.json").values())
