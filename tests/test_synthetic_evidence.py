"""Reject unpublished or altered walkthrough files in the checked Git snapshot."""

import hashlib
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
DIRECTORY = Path("docs/evidence/v2-synthetic-review")


def _git(*args):
    subprocess.run(["git", *args], check=True, capture_output=True)


def _check(*args):
    return subprocess.run(
        [sys.executable, str(ROOT / "scripts/check_evidence.py"), *args],
        capture_output=True,
        text=True,
    )


@pytest.fixture
def snapshot(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    shutil.copytree(ROOT / DIRECTORY, DIRECTORY)
    (DIRECTORY.parent / "verification.json").write_bytes(b'{"artifact_sha256":{}}')
    _git("init", "-q")
    _git("config", "core.autocrlf", "false")
    _git("add", "-f", "--", "docs/evidence")
    _git(
        "-c",
        "user.name=fixture",
        "-c",
        "user.email=test@example.invalid",
        "commit",
        "--no-gpg-sign",
        "-qm",
        "approved synthetic aggregate",
    )
    return DIRECTORY


@pytest.mark.parametrize("change", ["extra", "report", "image", "rehashed", "missing"])
def test_public_snapshot_cannot_be_expanded_or_replaced(snapshot, change):
    if change == "extra":
        (snapshot / "case-explanations.jsonl").write_bytes(b"{}")
    elif change == "missing":
        (snapshot / "costs.png").unlink()
    elif change == "image":
        (snapshot / "costs.png").write_bytes(b"replacement")
    else:
        report = snapshot / "report.html"
        report.write_bytes(b"<h1>replacement</h1>")
        if change == "rehashed":
            path = snapshot / "evidence.json"
            record = json.loads(path.read_bytes())
            record["artifact_sha256"]["report.html"] = hashlib.sha256(
                report.read_bytes()
            ).hexdigest()
            path.write_bytes(json.dumps(record).encode())
    _git("add", "-Af", "--", str(snapshot))
    result = _check("--staged")
    assert result.returncode != 0 and "v2-synthetic-review" in result.stderr
    assert _check().returncode == 0


def test_blob_check_excludes_unstaged_work_but_checks_committed_files(snapshot):
    (snapshot / "costs.png").write_bytes(b"uncommitted")
    assert _check("--staged").returncode == 0
    _git("add", "--", str(snapshot))
    _git(
        "-c",
        "user.name=fixture",
        "-c",
        "user.email=test@example.invalid",
        "commit",
        "--no-gpg-sign",
        "-qm",
        "tamper",
    )
    assert _check().returncode != 0
