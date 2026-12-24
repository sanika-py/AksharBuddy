"""Paired OCR release check. Does not print image names or document content."""
import argparse
import json
import statistics
from pathlib import Path


def read(path):
    rows = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        item = json.loads(line)
        if item["file"] in rows or "error" in item:
            raise ValueError("Duplicate or failed case. Resolve before comparing.")
        rows[item["file"]] = item
    return rows


def compare(before, after):
    if not before or before.keys() != after.keys():
        raise ValueError("Need identical nonempty file sets.")
    metrics = {}
    for file, old in before.items():
        new = after[file]
        for key in ("category", "language", "variant", "inputHash", "referenceHash", "expected"):
            if old.get(key) != new.get(key):
                raise ValueError("Input or reference mismatch.")
        if not old.get("inputHash") or not old.get("referenceHash"):
            raise ValueError("Re-score both versions with hashes enabled.")
        group = old["category"] + "/" + old["language"]
        data = metrics.setdefault(group, dict(before=[], after=[], lost_fields=0, worse_cells=0))
        data["before"].append(old["cer"])
        data["after"].append(new["cer"])
        data["lost_fields"] += sum(1 for k, hit in old["field_hits"].items()
                                   if hit and not new["field_hits"].get(k))
        if old.get("correct", 0) > new.get("correct", 0):
            data["worse_cells"] += 1
    for data in metrics.values():
        data["count"] = len(data["before"])
        for key in ("before", "after"):
            data[key] = statistics.mean(data[key])
        data["pass"] = (not data["lost_fields"] and not data["worse_cells"]
                        and data["after"] <= data["before"] and data["after"] <= .05)
    return metrics


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("before", type=Path)
    parser.add_argument("after", type=Path)
    args = parser.parse_args()
    report = compare(read(args.before), read(args.after))
    print(json.dumps(report, indent=2))
    raise SystemExit(int(not all(row["pass"] for row in report.values())))
