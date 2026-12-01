"""Read-only expert consensus from an explicitly approved, locally supplied JSON feed."""
import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
from src.expert_consensus import approved_feed_config, validate_feed, caption
from src.fpl_feed import fetch_analysis_snapshot
from src.rendering.expert_consensus import render


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--feed",type=Path,required=True)
    p.add_argument("--output-dir",type=Path,required=True)
    args=p.parse_args()
    cfg=approved_feed_config(json.loads(Path("config/expert_consensus.json").read_text()))
    payload=json.loads(args.feed.read_text())
    snapshot=fetch_analysis_snapshot()
    bootstrap=snapshot["bootstrap"]
    event=next((e for e in bootstrap["events"] if e["id"]==snapshot["next_gameweek"]),None)
    if event is None:
        raise ValueError("No upcoming official FPL gameweek")
    data=validate_feed(payload,bootstrap,event,datetime.now(timezone.utc),cfg)
    args.output_dir.mkdir(parents=True,exist_ok=True)
    render(data,bootstrap,"America/New_York",args.output_dir)
    (args.output_dir/"caption.txt").write_text(caption(data),encoding="utf-8")
    print("Validated draft only; X posts: 0")


if __name__=="__main__":
    main()
