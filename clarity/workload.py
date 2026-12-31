"""Language-model workload for a single mix, without any transcript or speaker data."""

import re
import threading

from .common import read, write


class Meter:
    """Collect token receipts across the mix's worker threads, including exact cache hits."""

    def __init__(self):
        self.lock = threading.Lock()
        self.rows = {}

    def record(self, role, rates, usage, cached):
        with self.lock:
            row = self.rows.setdefault(
                role or "other",
                {"calls": 0, "input_tokens": 0, "output_tokens": 0, "cost": 0.0, "cached": 0, "missing": 0},
            )
            row["calls"] += 1
            row["cached"] += int(cached)
            if not usage or not {"input_tokens", "output_tokens"} <= usage.keys():
                row["missing"] += 1
                return
            ins, outs = usage["input_tokens"], usage["output_tokens"]
            row["input_tokens"] += ins
            row["output_tokens"] += outs
            row["cost"] += (ins * rates[0] + outs * rates[1]) / 1e9

    def save(self, folder, version, settings):
        # A selection, preview or cached playback must not replace a lecture's profile.
        if not self.rows or settings.manual or settings.ranges or settings.start or settings.stop:
            return
        write(
            folder / "workloads" / (version + ".json"),
            {
                "seconds": read(folder / "lecture.json")["duration"],
                "kind": "recorded",
                "frequency": settings.frequency,
                "depth": settings.depth,
                "rows": self.rows,
            },
        )


def load(folder):
    """Prefer the selected full mix. Older mixes may predate receipt tracking."""
    meta = read(folder / "lecture.json", {})
    for item in sorted(meta.get("versions", []), key=lambda v: v["id"] != meta.get("current")):
        version = item["id"]
        if re.fullmatch("[a-f0-9]{16}", version):
            data = read(folder / "workloads" / (version + ".json"))
            if data and data["seconds"] > 0 and data["rows"]:
                return {**data, "version": version}
    return None


def cost(row, rates):
    """Hold the observed input/output mix fixed for each candidate."""
    if row.get("missing"):
        return None
    return (row["input_tokens"] * rates[0] + row["output_tokens"] * rates[1]) / 1e9
