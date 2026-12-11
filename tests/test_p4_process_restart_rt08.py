import json
import os
from pathlib import Path
import subprocess
import sys


REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
ROUNDTRIP_SCRIPT = REPOSITORY_ROOT / "tests" / "runtime_p4_e2e_roundtrip.py"


def _run_roundtrip_process(mode, prefix):
    env = os.environ.copy()
    env["QT_QPA_PLATFORM"] = "offscreen"
    completed = subprocess.run(
        [sys.executable, str(ROUNDTRIP_SCRIPT), mode, str(prefix)],
        cwd=REPOSITORY_ROOT,
        env=env,
        check=False,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert completed.returncode == 0, (
        f"Round-trip subprocess {mode!r} failed with exit code "
        f"{completed.returncode}.\\nSTDOUT:\\n{completed.stdout}\\n"
        f"STDERR:\\n{completed.stderr}"
    )
    output_lines = [
        line for line in completed.stdout.splitlines()
        if line.startswith("{")
    ]
    assert output_lines, completed.stdout
    return json.loads(output_lines[-1])


def test_rt08_report_and_p4_evidence_survive_separate_process_restart(tmp_path):
    prefix = tmp_path / "rt08-process-restart"

    created = _run_roundtrip_process("create", prefix)
    reopened = _run_roundtrip_process("reopen", prefix)

    assert created["mode"] == "create"
    assert reopened["reopen_verified"] is True
    assert reopened["report_parity"] is True
    assert reopened["report_signature"] == created["report_signature"]
    assert reopened["report_row_count"] == created["report_row_count"]
    assert reopened["report_summary"] == created["report_summary"]
    assert reopened["stale_export_blocked"] is True
