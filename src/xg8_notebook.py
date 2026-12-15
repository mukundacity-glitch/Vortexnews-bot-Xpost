"""Execute the exact report cells from the vendored notebook, without its manual driver."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import types
from datetime import datetime, timezone

NOTEBOOK = Path(__file__).resolve().parents[1] / "notebooks" / "FINAL_XG-8 POST.ipynb"
SOURCE_SHA256 = "5661657b4f5d23837485b92398ee7d92d6d7dfaa077d0fa26ec18630926eb89b"
REPORTS = ("TEAM_STATS", "xG", "DEFCON", "GAME_STATE", "OPPONENT_EXPLOIT", "OWNERSHIP", "NEXT6_XPTS", "CHIP_STRATEGY")
ENTRYPOINTS = ("team_stats_main", "main", "defcon_main", "game_state_main", "exploit_main", "ownership_main", "xpts_next6_main", "chip_main")


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def source_cells():
    raw = NOTEBOOK.read_bytes()
    if sha(raw) != SOURCE_SHA256:
        raise ValueError("Notebook differs from reviewed exact Drive source")
    notebook = json.loads(raw)
    return ["".join(notebook["cells"][i]["source"]) for i in (3,5,7,9)]


def load_engine():
    module = types.ModuleType("_vortex_xg8_engine")
    sys.modules[module.__name__] = module
    for i, source in zip((3,5,7,9), source_cells()):
        exec(compile(source, f"{NOTEBOOK.name}:cell{i}", "exec"), module.__dict__)
    if tuple(module.REPORT_NAMES) != REPORTS:
        raise ValueError("Notebook report inventory differs")
    return module


def build(report, slot, root):
    from PIL import Image
    if report not in REPORTS:
        raise ValueError("Unknown report")
    engine = load_engine()
    root = root.resolve()
    root.mkdir(parents=True, exist_ok=True)
    old = Path.cwd()
    argv = sys.argv
    try:
        os.chdir(root)
        sys.argv = ["xg8-notebook"]
        engine._save_embedded_templates(root)
        engine._RUN_BOOT = engine.fpl_bootstrap()
        engine._RUN_FIXTURES = engine.fpl_fixtures()
        engine.EO = engine.sample_eo(engine._RUN_BOOT, root)
        engine._HISTORY_RUN_CACHE.clear()
        result = getattr(engine, ENTRYPOINTS[REPORTS.index(report)])()
        if result is None:
            raise ValueError("Notebook did not produce a current report")
        folder = root / report
        graphic, caption, metadata = [folder / n for n in ("1.png", "1.txt", "1.metadata.json")]
        body = caption.read_text(encoding="utf-8").strip()
        if not body or engine.x_len(body) > 280 or len(re.findall(r"(?<!\w)#\w+", body)) != 3:
            raise ValueError("Invalid notebook caption")
        with Image.open(graphic) as image:
            if image.size != (2160,3840) or image.format != "PNG":
                raise ValueError("Expected original 4K portrait PNG")
            image.verify()
        meta = json.loads(metadata.read_text(encoding="utf-8"))
        if meta.get("report") != report:
            raise ValueError("Report identity mismatch")
        checked = datetime.now(timezone.utc)
        retrieved = datetime.fromisoformat(meta["retrieved_utc"].replace("Z","+00:00"))
        if not 0 <= (checked-retrieved).total_seconds() <= 86400:
            raise ValueError("Report source retrieval is stale")
        out = root / "ready"
        out.mkdir(exist_ok=False)
        from src.editorial_copy import report_caption
        for p in (graphic, caption, metadata):
            (out / p.name).write_bytes(p.read_bytes())
        # Preserve the exact notebook and data; the published caption is an
        # editorial wrapper around the verified source caption.
        body=report_caption(report,body)
        if engine.x_len(body)>280:
            raise ValueError("Edited caption exceeds X limit")
        (out / "1.txt").write_text(body+"\n",encoding="utf-8")
        manifest = {"slot":slot,"report":report,"generated_at":checked.isoformat(),
                    "source_sha256":SOURCE_SHA256,
                    "sha256":{p.name:sha((out / p.name).read_bytes()) for p in (graphic,caption,metadata)}}
        (out / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
        print(f"Verified {report}, 2160x3840, {engine.x_len(body)} weighted characters")
    finally:
        os.chdir(old)
        sys.argv = argv


if __name__ == "__main__":
    p=argparse.ArgumentParser()
    p.add_argument("--report", choices=REPORTS, required=True)
    p.add_argument("--slot", required=True)
    p.add_argument("--output", type=Path, required=True)
    a=p.parse_args()
    build(a.report,a.slot,a.output)
