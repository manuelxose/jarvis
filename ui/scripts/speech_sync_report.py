"""Measure, from the photographed frames, whether the reactor's light follows the level that was played.

Usage: python scripts/speech_sync_report.py <dir written by speech-sync.mjs>
Writes report.json and strip.png (frames in time order with the measured level under each) into that directory.
"""
import json
import math
import sys
from pathlib import Path

from PIL import Image, ImageDraw

EXTENT = 3.0  # reactor units from the centre to the edge of the photographed square


def crop(path: Path, meta: dict) -> Image.Image:
    """The reactor square out of a screencast frame, whatever size the browser delivered it at."""
    im = Image.open(path).convert("RGB")
    k = im.width / meta["viewport"]["width"]
    c = meta["clip"]
    return im.crop((int(c["x"] * k), int(c["y"] * k), int((c["x"] + c["width"]) * k), int((c["y"] + c["width"]) * k)))


def region_means(image: Image.Image) -> dict[str, float]:
    """Mean luminance (0..255) of the parts of the reactor, by radius in reactor units."""
    im = image.convert("L").resize((240, 240), Image.BILINEAR)
    px = im.load()
    sums = {"core": [0.0, 0], "triangle": [0.0, 0], "sectors": [0.0, 0], "outer_field": [0.0, 0]}
    for y in range(240):
        for x in range(240):
            ux, uy = (x - 119.5) / 120 * EXTENT, (y - 119.5) / 120 * EXTENT
            r = math.hypot(ux, uy)
            key = "core" if r < 0.35 else "triangle" if r < 0.8 else "sectors" if 0.95 < r < 1.5 and abs(uy) > 0.3 else "outer_field" if 1.9 < r < 2.9 else None
            if key:
                sums[key][0] += px[x, y]
                sums[key][1] += 1
    return {k: s / n for k, (s, n) in sums.items()}


def pearson(a: list[float], b: list[float]) -> float:
    n = len(a)
    ma, mb = sum(a) / n, sum(b) / n
    cov = sum((x - ma) * (y - mb) for x, y in zip(a, b))
    va, vb = sum((x - ma) ** 2 for x in a), sum((y - mb) ** 2 for y in b)
    return cov / math.sqrt(va * vb) if va and vb else 0.0


def main(directory: Path) -> None:
    frames = json.loads((directory / "frames.json").read_text())
    meta = json.loads((directory / "states.json").read_text())
    samples = [s for s in json.loads((directory / "playback-log.json").read_text()) if s["kind"] == "output"]

    def level_at(t: float, lag: float = 0.0) -> float:
        """Level of the newest slice published before t - lag; a slice older than 250 ms is stale, as in the UI."""
        best = None
        for s in samples:
            if s["t"] <= t - lag:
                best = s
            else:
                break
        return best["level"] if best and t - lag - best["t"] <= 0.25 else 0.0

    for f in frames:
        f["level"] = level_at(f["t"])
        f["regions"] = region_means(crop(directory / f["name"], meta))
        f["state"] = next((s["state"] for s in reversed(meta["states"]) if s["t"] <= f["t"]), meta["states"][0]["state"])

    start, end = samples[0]["t"], samples[-1]["t"]
    during = [f for f in frames if start <= f["t"] <= end + 0.1]
    before = [f for f in frames if f["t"] < start - 0.05]
    after = [f for f in frames if f["t"] > end + 1.5]
    mean = lambda rows, key: sum(r["regions"][key] for r in rows) / max(1, len(rows))  # noqa: E731

    report = {
        "frames": len(frames),
        "frames_during_speech": len(during),
        "speech_seconds": round(end - start, 2),
        "output_samples": len(samples),
        "samples_with_spectrum": sum(1 for s in samples if s.get("bands")),
        "states_seen": sorted({f["state"] for f in frames}),
        "correlation_level_vs_luminance": {},
        "best_lag_ms": {},
        "correlation_at_best_lag": {},
        "mean_luminance": {},
    }
    for key in ("core", "triangle", "sectors", "outer_field"):
        lum = [f["regions"][key] for f in during]
        report["correlation_level_vs_luminance"][key] = round(pearson([f["level"] for f in during], lum), 3)
        lags = [i / 100 for i in range(0, 41, 2)]
        scores = [pearson([level_at(f["t"], lag) for f in during], lum) for lag in lags]
        report["best_lag_ms"][key] = round(lags[scores.index(max(scores))] * 1000)
        report["correlation_at_best_lag"][key] = round(max(scores), 3)
        report["mean_luminance"][key] = {
            "silence_before": round(mean(before, key), 1),
            "loud_frames": round(mean([f for f in during if f["level"] > 0.08], key), 1),
            "quiet_frames_inside_speech": round(mean([f for f in during if f["level"] < 0.01], key), 1),
            "silence_after": round(mean(after, key), 1),
        }
    (directory / "report.json").write_text(json.dumps(report, indent=2))
    print(json.dumps(report, indent=2))

    # A strip of frames across the speech, the played level drawn under each.
    picks = [during[int(i * (len(during) - 1) / 9)] for i in range(10)] if len(during) >= 10 else during
    picks = before[-1:] + picks + after[-1:]
    side = 300
    per_row = 6
    cell = side + 26
    strip = Image.new("RGB", (side * per_row, cell * math.ceil(len(picks) / per_row)), (0, 0, 0))
    draw = ImageDraw.Draw(strip)
    peak = max(f["level"] for f in frames) or 1.0
    for i, f in enumerate(picks):
        x, y = (i % per_row) * side, (i // per_row) * cell
        strip.paste(crop(directory / f["name"], meta).resize((side, side), Image.LANCZOS), (x, y))
        draw.rectangle((x + 4, y + side + 8, x + 4 + (side - 8) * f["level"] / peak, y + side + 18), fill=(39, 207, 255))
        draw.text((x + 6, y + 4), f"{f['t'] - start:+.2f}s  level {f['level']:.3f}  {f['state']}", fill=(196, 245, 255))
    strip.save(directory / "strip.png")


if __name__ == "__main__":
    main(Path(sys.argv[1]))
