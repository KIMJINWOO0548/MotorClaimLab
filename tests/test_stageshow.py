"""The README tour must stay tied to the public aggregate dashboard."""

import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_stageshow_preview_matches_its_public_inputs_and_readme():
    media = ROOT / "docs/media"
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    manifest = json.loads((media / "monitoring.json").read_bytes())
    assert manifest["scenes"] == ["기준 충족", "성능 저하 검토", "재학습 요청"]
    assert set(manifest["sha256"]) == {
        "docs/index.html",
        "demo/stageshow/Monitoring.jsx",
        "demo/stageshow/monitoring.css",
        "demo/stageshow/render.mjs",
        "docs/media/monitoring.gif",
        "docs/media/monitoring.mp4",
        "docs/media/monitoring-mobile.gif",
    }
    for name, digest in manifest["sha256"].items():
        assert hashlib.sha256((ROOT / name).read_bytes()).hexdigest() == digest
        if name.startswith("docs/"):
            assert name in readme
    assert (media / "monitoring.gif").read_bytes().startswith(b"GIF89a")
    assert (media / "monitoring-mobile.gif").read_bytes().startswith(b"GIF89a")
    assert (media / "monitoring.mp4").read_bytes()[4:8] == b"ftyp"
