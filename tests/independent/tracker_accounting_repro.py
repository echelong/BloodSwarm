#!/usr/bin/env python3
"""Regression repro for whole-torrent tracker remaining-byte accounting.

Runs inside the isolated TUN namespace. This file is intentionally strict about
the required behavior: a selective download must not announce completed/left=0
while other torrent pieces remain missing.
"""
import json
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import verify  # noqa: E402
from testns import TestNetwork  # noqa: E402

FILES = verify.FILES
SELECT = "0,2"


def client_announces(tracker):
    with tracker.lock:
        return [dict(r) for r in tracker.records if r.get("is_bloodswarm")]


def main():
    evidence = Path(os.environ.get("BS_EVIDENCE_DIR", tempfile.mkdtemp(prefix="bs-tracker-repro-")))
    evidence.mkdir(parents=True, exist_ok=True)
    net = TestNetwork()
    verify.NET = net
    proxy = verify.Proxy(inject_request=False)
    tracker = verify.Tracker((verify.PROXY_IP, proxy.port))
    fixture = evidence / "fixture"
    fixture.mkdir()
    manifest, expected = verify.make_fixture(fixture, tracker.url)
    seeder = verify.ReferenceSeeder(manifest, evidence / "seeder.json")
    seeder.start()
    dest = evidence / "dest_selective"
    result_path = evidence / "result_selective.json"
    failures = []

    def check(name, cond, detail=""):
        status = "PASS" if cond else "FAIL"
        print(f"{status}: {name}: {detail}")
        if not cond:
            failures.append({"name": name, "detail": str(detail)})

    try:
        run = verify.run_harness(
            "selective", manifest, dest, tracker.url, result_path,
            select=SELECT, extra_env={}, timeout=180,
        )
        report = run.get("report") or {}
        announces = client_announces(tracker)
        files = verify.final_files(dest)
        selected_ok = (
            files.get(FILES[0][0]) == expected[FILES[0][0]]
            and files.get(FILES[2][0]) == expected[FILES[2][0]]
            and FILES[1][0] not in files
        )
        check("selective files materialized", selected_ok, sorted(files))
        check("selected pieces verified", report.get("ok") is True and report.get("pieces_verified") == report.get("pieces_selected"), report.get("error", report))
        check("uploaded=0 always", announces and all(r["uploaded"] == 0 for r in announces), announces)
        check("port=0 always", announces and all(r["port"] == 0 for r in announces), announces)
        started = [r for r in announces if r["event"] == "started"]
        check(
            "started left is whole-torrent remaining, not selected-only size",
            bool(started) and started[0]["left"] == manifest["total_size"],
            {"started": started, "total_size": manifest["total_size"], "selected_bytes": FILES[0][1] + FILES[2][1]},
        )
        completed = [r for r in announces if r["event"] == "completed"]
        check(
            "selective completion does not announce completed",
            len(completed) == 0,
            announces,
        )
        check(
            "no announce claims left=0 while unselected pieces remain",
            all(r["left"] > 0 for r in announces),
            announces,
        )
        check(
            "completed_event_reported is false for partial selection",
            report.get("completed_event_reported") is False,
            report.get("completed_event_reported"),
        )
        (evidence / "announces.json").write_text(json.dumps(announces, indent=2))
        (evidence / "report.json").write_text(json.dumps(report, indent=2, default=str))

        # Interrupt a selective download, then resume from staging. The resumed
        # session must keep whole-torrent left > 0 and must not announce completed.
        dest_resume = evidence / "dest_selective_resume"
        interrupted = verify.run_harness(
            "crash", manifest, dest_resume, tracker.url, evidence / "result_selective_crash.json",
            select=SELECT, extra_env={}, kill_after_ms=15, timeout=90,
        )
        tidx = len(client_announces(tracker))
        resume = verify.run_harness(
            "selective", manifest, dest_resume, tracker.url, evidence / "result_selective_resume.json",
            select=SELECT, expect_resume=True, extra_env={}, timeout=180,
        )
        resume_ann = client_announces(tracker)[tidx:]
        resume_rep = resume.get("report") or {}
        check("interrupted selective download kept staging", interrupted.get("exit_code") is not None, interrupted.get("stderr", "")[-200:])
        check("resumed selective session does not announce completed", not any(r["event"] == "completed" for r in resume_ann), resume_ann)
        check("resumed selective left stays above zero", resume_ann and all(r["left"] > 0 for r in resume_ann), resume_ann)
        check("resumed selective completed_event_reported is false", resume_rep.get("completed_event_reported") is False, resume_rep)
        check("resumed selective verified selected pieces", resume_rep.get("ok") is True and resume_rep.get("pieces_verified") == resume_rep.get("pieces_selected"), resume_rep)

        # Complete download of every file must announce completed with left=0.
        tidx = len(client_announces(tracker))
        dest_complete = evidence / "dest_complete"
        complete = verify.run_harness(
            "complete", manifest, dest_complete, tracker.url, evidence / "result_complete.json",
            extra_env={}, timeout=180,
        )
        complete_ann = client_announces(tracker)[tidx:]
        complete_rep = complete.get("report") or {}
        complete_files = verify.final_files(dest_complete)
        check("complete download files match", all(complete_files.get(k) == v for k, v in expected.items()) and len(complete_files) == len(expected), sorted(complete_files))
        check("complete download announces completed with left=0", any(r["event"] == "completed" and r["left"] == 0 and r["uploaded"] == 0 for r in complete_ann), complete_ann)
        check("complete download completed_event_reported", complete_rep.get("completed_event_reported") is True, complete_rep)

        # Content already complete when the session starts must not send completed again.
        tidx = len(client_announces(tracker))
        restart = verify.run_harness(
            "restart", manifest, dest_complete, tracker.url, evidence / "result_restart.json",
            extra_env={}, timeout=60,
        )
        restart_ann = client_announces(tracker)[tidx:]
        check("already-complete restart sends no tracker announce", len(restart_ann) == 0, restart_ann)
        check("already-complete restart does not report completed", (restart.get("report") or {}).get("completed_event_reported") is not True, restart.get("report"))

        # Recheck is local-only and must not announce.
        tidx = len(client_announces(tracker))
        # Force a failed write by pointing the destination at a non-directory path.
        blocked_dest = evidence / "not_a_directory"
        blocked_dest.write_text("nope")
        failed = verify.run_harness(
            "complete", manifest, blocked_dest, tracker.url, evidence / "result_failed_write.json",
            extra_env={}, timeout=60,
        )
        failed_ann = client_announces(tracker)[tidx:]
        check("failed destination does not announce completed", not any(r["event"] == "completed" for r in failed_ann), failed_ann)
        check("failed destination is not ok", (failed.get("report") or {}).get("ok") is not True, failed.get("report"))
    finally:
        seeder.stop()
        proxy.stop()
        tracker.stop()
        net.stop()

    print(json.dumps({"ok": not failures, "failures": failures, "evidence": str(evidence)}, indent=2))
    return 0 if not failures else 1


if __name__ == "__main__":
    sys.exit(main())
