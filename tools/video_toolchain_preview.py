"""Generate local, non-publishing clip previews from an authorized video."""
import argparse
import json
import math
from pathlib import Path
import subprocess


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    source = args.source.resolve(strict=True)
    args.output.mkdir(parents=True, exist_ok=True)
    duration = float(subprocess.check_output([
        "ffprobe", "-v", "error", "-show_entries", "format=duration",
        "-of", "default=noprint_wrappers=1:nokey=1", str(source),
    ], text=True))
    if not math.isfinite(duration) or not 0 < duration <= 3600:
        raise ValueError("Source must be a finite video at most one hour long")

    from clipsai import ClipFinder, Transcriber

    transcription = Transcriber().transcribe(audio_file_path=str(source))
    clips = ClipFinder().find_clips(transcription=transcription)
    manifest = []
    for clip in clips:
        start, end = float(clip.start_time), float(clip.end_time)
        if not (math.isfinite(start) and math.isfinite(end)):
            continue
        if not 0 <= start < end <= duration + 0.5:
            continue
        end = min(end, duration, start + 90)
        if end - start < 3:
            continue
        filename = f"clip-{len(manifest) + 1:02d}.mp4"
        subprocess.run([
            "ffmpeg", "-nostdin", "-v", "error", "-y", "-ss", str(start),
            "-i", str(source), "-t", str(end - start),
            "-map", "0:v:0", "-map", "0:a:0?", "-c:v", "libx264",
            "-pix_fmt", "yuv420p", "-c:a", "aac", "-movflags", "+faststart",
            str(args.output / filename),
        ], check=True)
        manifest.append({"file": filename, "start_seconds": start, "end_seconds": end})
        if len(manifest) == 5:
            break
    if not manifest:
        raise RuntimeError("ClipsAI found no usable clips")
    (args.output / "manifest.json").write_text(json.dumps({
        "status": "preview_only", "clips": manifest,
        "publication": "not_requested",
    }, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
