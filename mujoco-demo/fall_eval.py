"""Measure the CCTV 04 fallen-worker check on labelled frames.

Give frames with a fallen worker in the floor zone (``--fallen``) and frames without one
(``--normal``, upright workers are welcome). Florence-2 runs once per frame; the raw predictions
are saved so other aspect-ratio limits and window rules can be scored again without the model
(``--rescore``).

    python fall_eval.py --camera data/scene.json --polygon '[[x, y], ...]' \\
        --fallen fall/*.jpg --normal normal/*.jpg --output vlm_results/fall_eval

Frames in each group should be in capture order; the event rule slides a window over them.
"""

import argparse
import json
import math
import os
import time
from pathlib import Path

from fall_vlm import DEFAULT_MODEL, LYING_ASPECT_RATIO, fallen_workers, zone_crop

# 발표 콘솔(control/scripts/warehouse_fall.py)의 규칙: 최신 5장 중 2장 이상이면 경고.
WINDOW = 5
MIN_POSITIVE = 2
ASPECTS = (1.0, 1.2, LYING_ASPECT_RATIO, 1.5, 1.8)


def percentile(values, q):
    """Nearest-rank percentile (the ``ceil(q/100 * n)``-th smallest value)."""
    ordered = sorted(values)
    return ordered[max(0, math.ceil(q / 100 * len(ordered)) - 1)]


def alarmed_windows(positives, window, min_positive):
    """Alarms over every run of ``window`` consecutive frames: ``(alarmed, total)``."""
    if window < 1 or not 1 <= min_positive <= window:
        raise ValueError("Need window >= 1 and 1 <= min_positive <= window")
    total = max(0, len(positives) - window + 1)
    alarmed = sum(sum(positives[start:start + window]) >= min_positive for start in range(total))
    return alarmed, total


def _rate(hit, total):
    return hit / total if total else None


def score(records, camera, polygon, aspect, window=WINDOW, min_positive=MIN_POSITIVE):
    """Frame and event rates for one aspect-ratio limit. Records come from ``run_model``."""
    positives = {"fallen": [], "normal": []}
    for record in records:
        boxes = fallen_workers(record["prediction"], camera, polygon, record["bounds"], aspect)
        positives[record["label"]].append(bool(boxes))
    fallen, normal = positives["fallen"], positives["normal"]
    fallen_alarms, fallen_windows = alarmed_windows(fallen, window, min_positive)
    normal_alarms, normal_windows = alarmed_windows(normal, window, min_positive)
    return {
        "min_aspect": aspect,
        "fallen_frames": len(fallen),
        "frame_recall": _rate(sum(fallen), len(fallen)),
        "normal_frames": len(normal),
        "frame_false_alarm_rate": _rate(sum(normal), len(normal)),
        "fallen_windows": fallen_windows,
        "event_recall": _rate(fallen_alarms, fallen_windows),
        "normal_windows": normal_windows,
        "event_false_alarm_rate": _rate(normal_alarms, normal_windows),
        "missed_fallen_frames": [r["image"] for r, hit in
                                 zip((r for r in records if r["label"] == "fallen"), fallen) if not hit],
        "flagged_normal_frames": [r["image"] for r, hit in
                                  zip((r for r in records if r["label"] == "normal"), normal) if hit],
    }


def summarize(records, camera, polygon, aspects=ASPECTS, window=WINDOW, min_positive=MIN_POSITIVE):
    timings = [r["model_ms"] for r in records if r.get("model_ms") is not None]
    return {
        "window": window, "min_positive": min_positive,
        "results": [score(records, camera, polygon, aspect, window, min_positive) for aspect in aspects],
        "model_ms": {"count": len(timings),
                     "mean": sum(timings) / len(timings) if timings else None,
                     "p95": percentile(timings, 95) if timings else None},
        "note": ("Frame rates count any fallen-worker box in the zone. Event rates slide the window over "
                 "each group in the given order, so they assume frames are consecutive captures. "
                 "model_ms is wall time of one detect call on the cropped frame, excluding image loading. "
                 "Results hold only for these frames, camera and zone."),
    }


def run_model(groups, camera, polygon, detector):
    """Run the VLM once per frame and keep the raw prediction for rescoring."""
    from PIL import Image

    bounds = list(zone_crop(camera, polygon))
    records = []
    for label, paths in groups:
        for path in paths:
            with Image.open(path) as source:
                image = source.convert("RGB")
            if image.size != (camera["width"], camera["height"]):
                raise ValueError(f"{path}: frame size {image.size} does not match the calibration")
            crop = image.crop(tuple(bounds))
            started = time.perf_counter()
            prediction = detector.detect(crop)
            model_ms = (time.perf_counter() - started) * 1000
            records.append({"image": str(path), "label": label, "bounds": bounds,
                            "prediction": {"labels": list(prediction.get("labels", [])),
                                           "bboxes": [list(map(float, b)) for b in prediction.get("bboxes", [])]},
                            "model_ms": model_ms})
            print(f"{path.name} [{label}] {model_ms:.0f} ms labels={records[-1]['prediction']['labels']}",
                  flush=True)
    return records


def _aspects(text):
    values = [float(value) for value in text.split(",")]
    if not values or any(not math.isfinite(v) or v <= 0 for v in values):
        raise argparse.ArgumentTypeError("aspect limits must be positive numbers")
    return values


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--camera", type=Path, required=True, help="scene.json with cameras.<view>")
    parser.add_argument("--view", default="cctv_4")
    parser.add_argument("--polygon", type=json.loads, required=True, help="floor zone [[x, y], ...]")
    parser.add_argument("--fallen", nargs="*", type=Path, default=[])
    parser.add_argument("--normal", nargs="*", type=Path, default=[])
    parser.add_argument("--rescore", type=Path, help="predictions.jsonl from an earlier run; skips the model")
    parser.add_argument("--aspects", type=_aspects, default=list(ASPECTS),
                        help="comma-separated aspect-ratio limits to compare")
    parser.add_argument("--window", type=int, default=WINDOW)
    parser.add_argument("--min-positive", type=int, default=MIN_POSITIVE)
    parser.add_argument("--model", default=os.environ.get("WAREHOUSE_FALL_MODEL", DEFAULT_MODEL))
    parser.add_argument("--device", choices=("cpu", "cuda", "mps"),
                        default=os.environ.get("WAREHOUSE_FALL_DEVICE", "cpu"))
    parser.add_argument("--output", type=Path, default=Path("vlm_results/fall_eval"))
    args = parser.parse_args()
    if args.window < 1 or not 1 <= args.min_positive <= args.window:
        parser.error("need --window >= 1 and 1 <= --min-positive <= --window")
    camera = json.loads(args.camera.read_text(encoding="utf-8"))["cameras"][args.view]
    polygon = [tuple(point) for point in args.polygon]
    args.output.mkdir(parents=True, exist_ok=True)

    if args.rescore is not None:
        records = [json.loads(line) for line in args.rescore.read_text(encoding="utf-8").splitlines() if line]
    else:
        if not args.fallen and not args.normal:
            parser.error("give --fallen and/or --normal frames, or --rescore")
        for path in [*args.fallen, *args.normal]:
            if not path.is_file():
                parser.error(f"Image not found: {path}")
        from fall_vlm import FlorenceFallDetector

        detector = FlorenceFallDetector(args.model, args.device)
        records = run_model([("fallen", args.fallen), ("normal", args.normal)], camera, polygon, detector)
        with (args.output / "predictions.jsonl").open("w", encoding="utf-8") as file:
            for record in records:
                file.write(json.dumps(record, ensure_ascii=False) + "\n")

    summary = summarize(records, camera, polygon, args.aspects, args.window, args.min_positive)
    summary.update(model=None if args.rescore else args.model,
                   device=None if args.rescore else args.device, view=args.view, polygon=args.polygon)
    (args.output / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    for row in summary["results"]:
        print(f"aspect>={row['min_aspect']}: frame recall={row['frame_recall']} "
              f"false alarm={row['frame_false_alarm_rate']} | event recall={row['event_recall']} "
              f"false alarm={row['event_false_alarm_rate']}")
    print(f"Saved to {args.output.resolve()}")


if __name__ == "__main__":
    main()
