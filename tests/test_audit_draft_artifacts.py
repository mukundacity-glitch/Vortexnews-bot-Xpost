import hashlib
import json

from PIL import Image
import pytest
from tools.audit_draft_artifacts import SIZES, audit


def preview(root):
    rows = []
    for kind, size in SIZES.items():
        key = f"preview:gw14:{kind}"
        row = {"kind": kind, "key": key, "gameweek": 14, "status": "generated"}
        if kind == "price":
            row["status"] = "baseline_recorded"
        else:
            directory = root / key.replace(":", "-")
            directory.mkdir()
            Image.new("RGB", size, "white").save(directory / "board.png")
            (directory / "caption.txt").write_text("FPL preview", encoding="utf-8")
            row["hashes"] = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in directory.iterdir()}
        rows.append(row)
    manifest = {"mode": "read_only_draft", "x_posts": 0, "results": rows}
    write_manifest(root, manifest)
    return manifest


def write_manifest(root, manifest):
    (root / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")


def test_integrated_artifact_contract(tmp_path):
    preview(tmp_path)
    assert audit(tmp_path) == {"drafts": 11, "files_verified": 20, "x_posts": 0}


def test_missing_review_fails(tmp_path):
    manifest = preview(tmp_path)
    manifest["results"] = [r for r in manifest["results"] if r["kind"] != "manager_review"]
    write_manifest(tmp_path, manifest)
    with pytest.raises(ValueError, match="Missing"):
        audit(tmp_path)


def test_wrong_dimensions_fail_even_with_valid_hash(tmp_path):
    manifest = preview(tmp_path)
    row = manifest["results"][0]
    path = tmp_path / row["key"].replace(":", "-") / "board.png"
    Image.new("RGB", (640, 480), "white").save(path)
    row["hashes"][path.name] = hashlib.sha256(path.read_bytes()).hexdigest()
    write_manifest(tmp_path, manifest)
    with pytest.raises(ValueError, match="dimensions"):
        audit(tmp_path)


def test_untracked_files_fail(tmp_path):
    preview(tmp_path)
    (tmp_path / "stray.txt").write_text("not audited")
    with pytest.raises(ValueError, match="Untracked"):
        audit(tmp_path)


def test_spacing_violation_fails(tmp_path):
    manifest = preview(tmp_path)
    for row in manifest["results"][:2]:
        row.update(release_status="reserved", scheduled_for="2026-12-02T12:00:00Z")
    write_manifest(tmp_path, manifest)
    with pytest.raises(ValueError, match="spacing"):
        audit(tmp_path)
