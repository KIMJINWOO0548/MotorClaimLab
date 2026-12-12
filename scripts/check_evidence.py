"""Verify evidence hashes against actual Git blobs, independent of checkout EOLs."""

import argparse
import hashlib
import json
import subprocess
from pathlib import PurePosixPath

# Frozen synthetic walkthrough from 77a3e01. Keep the trust anchor outside its directory.
SYNTHETIC = "docs/evidence/v2-synthetic-review"
SYNTHETIC_SHA256 = "0a58e3342a412406af1c09e6c0d5f3f664eacc65797e8276d87f7b7223284efa"


def check_synthetic(blob, staged):
    listing = ["ls-files", "-z"] if staged else ["ls-tree", "-rz", "--name-only", "HEAD"]
    entries = subprocess.check_output(["git", *listing, "--", SYNTHETIC]).split(b"\0")
    allowed = ["costs.png", "evidence.json", "report.html"]
    if entries != [f"{SYNTHETIC}/{name}".encode() for name in allowed] + [b""]:
        raise SystemExit(f"{SYNTHETIC}: unexpected or missing public file")
    raw = blob(f"{SYNTHETIC}/evidence.json")
    if hashlib.sha256(raw).hexdigest() != SYNTHETIC_SHA256:
        raise SystemExit(f"{SYNTHETIC}: changed evidence manifest")
    for name, expected in json.loads(raw)["artifact_sha256"].items():
        if hashlib.sha256(blob(f"{SYNTHETIC}/{name}")).hexdigest() != expected:
            raise SystemExit(f"{SYNTHETIC}/{name}: SHA-256 mismatch")
    print(f"PASS {SYNTHETIC}: frozen manifest, aggregate report and screenshot")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--staged", action="store_true", help="Check index before commit")
    args = parser.parse_args()
    prefix = ":" if args.staged else "HEAD:"

    def blob(path):
        parts = PurePosixPath(path).parts
        if parts[:2] != ("docs", "evidence") or ".." in parts:
            raise ValueError(f"Unexpected evidence path: {path}")
        return subprocess.check_output(["git", "show", prefix + path])

    manifest = json.loads(blob("docs/evidence/verification.json"))
    mismatches = [
        path
        for path, expected in manifest["artifact_sha256"].items()
        if hashlib.sha256(blob(path)).hexdigest() != expected
    ]
    if mismatches:
        raise SystemExit("Evidence SHA-256 mismatch: " + ", ".join(mismatches))
    print(f"PASS {len(manifest['artifact_sha256'])} published evidence Git blobs")
    check_synthetic(blob, args.staged)


if __name__ == "__main__":
    main()
