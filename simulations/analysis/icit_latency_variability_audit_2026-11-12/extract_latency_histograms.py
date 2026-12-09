#!/usr/bin/env python3
"""Extract preserved per-run INET latency histogram summaries; never runs simulations."""
from __future__ import annotations

import csv
import gzip
import hashlib
import json
import re
import statistics
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
SYNTHESIS = ROOT / "simulations/analysis/icit2027_editorial_synthesis_2026-10-27"
ASSETS = ROOT / "simulations/analysis/icit2027_publication_assets_2026-10-27"
OUT = Path(__file__).resolve().parent
METRICS = SYNTHESIS / "execution_metrics.csv"
C4_CUTOFF = SYNTHESIS / "c4_cutoff.json"

PAPER_NAME = {"C0": "C0", "C1": "C1", "C3": "C2", "C4": "C3"}
DISPLAY_FLOW = re.compile(r"\b(F\d{2})\s+RX\b")


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def read_metrics() -> list[dict[str, str]]:
    with METRICS.open(newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def sca_histograms(path: Path):
    """Yield histogram records while streaming one compressed SCA file."""
    with gzip.open(path, "rt", encoding="utf-8", errors="replace") as stream:
        record = None
        for line in stream:
            if line.startswith("statistic "):
                if record:
                    yield record
                m = re.match(r"statistic\s+(.+?)\s+(latency|imageCompletionLatency):histogram\s*$", line)
                record = {"module": m.group(1), "kind": m.group(2), "fields": {}, "display": ""} if m else None
            elif record:
                if line.startswith("field "):
                    parts = line.rstrip("\n").split(maxsplit=2)
                    if len(parts) == 3:
                        record["fields"][parts[1]] = parts[2]
                elif line.startswith("attr moduledisplaypath "):
                    record["display"] = line.split(" ", 2)[2].strip().strip('"')
        if record:
            yield record


def find_sca(run_root: Path) -> Path | None:
    candidates = list(run_root.glob("*-#0.sca.gz"))
    return candidates[0] if len(candidates) == 1 else None


def read_rx_csv(run_root: Path, flow: str, receiver: str) -> dict | None:
    paths = list(run_root.glob(f"**/{flow}-{receiver}-rx.csv*"))
    if len(paths) != 1:
        return None
    opener = gzip.open if paths[0].suffix == ".gz" else open
    with opener(paths[0], "rt", newline="", encoding="utf-8", errors="replace") as f:
        return next(csv.DictReader(f), None)


def read_tails(run_root: Path) -> dict:
    paths = list(run_root.glob("**/latency_upper_tails.json.gz"))
    if len(paths) != 1:
        return {}
    with gzip.open(paths[0], "rt", encoding="utf-8") as f:
        return json.load(f)


def main() -> None:
    rows = read_metrics()
    cutoff = json.loads(C4_CUTOFF.read_text(encoding="utf-8"))
    c4_ids = {x["execution_id"] for x in cutoff["included_rows"]}
    rows = [r for r in rows if (r["treatment"] != "C4" or r["execution_id"] in c4_ids)]
    counts = Counter(r["treatment"] for r in rows)
    expected = {"C0": 240, "C1": 240, "C3": 180, "C4": 90}
    if dict(counts) != expected:
        raise RuntimeError(f"Frozen execution count mismatch: {dict(counts)} != {expected}")

    output = []
    files_missing = []
    count_mismatches = []
    for ix, row in enumerate(rows, 1):
        report_path = ROOT / row["report_path"]
        # The older C0/C1/C2 report is nested under its validator result folder;
        # C4_result.json is stored directly at the execution root.
        run_root = report_path.parent if row["treatment"] == "C4" else report_path.parent.parent
        sca = find_sca(run_root)
        if sca is None:
            files_missing.append({"execution_id": row["execution_id"], "run_root": str(run_root),
                                  "reason": "expected exactly one compressed scalar file"})
            continue
        tails = read_tails(run_root)
        cache = {}
        for rec in sca_histograms(sca):
            if not rec["display"]:
                continue
            fm = DISPLAY_FLOW.search(rec["display"])
            if not fm:
                continue
            flow = fm.group(1)
            display_parts = rec["display"].split(".")
            # Preserve nested receiver paths such as Z3.ZCPU (transient sinks).
            receiver = ".".join(display_parts[1:-1]) if len(display_parts) >= 3 else ""
            if not receiver:
                continue
            fields = rec["fields"]
            count = int(float(fields.get("count", "0")))
            cache_key = (flow, receiver)
            if cache_key not in cache:
                cache[cache_key] = read_rx_csv(run_root, flow, receiver)
            rx = cache[cache_key]
            if rx is None:
                raise RuntimeError(f"{row['execution_id']}: receiver CSV missing for {flow}/{receiver}")
            expected_count = None
            expected_count = int(rx["measured_packets"] if rec["kind"] == "latency"
                                 else (rx.get("completed_images") or 0))
            if count != expected_count:
                count_mismatches.append({"execution_id": row["execution_id"], "flow": flow,
                                         "receiver": receiver, "kind": rec["kind"],
                                         "histogram_count": count, "rx_csv_count": expected_count})
            kind_key = "packet" if rec["kind"] == "latency" else "image"
            tail_info = tails.get(kind_key, {}).get(f"{flow}/{receiver}", {})
            output.append({
                "execution_id": row["execution_id"], "paper_treatment": PAPER_NAME[row["treatment"]],
                "historical_treatment": row["treatment"], "load": row["load"],
                "alignment": row["alignment"], "seed": row["seed"],
                "calendar_signature": row["calendar_signature"], "flow": flow,
                "receiver": receiver, "measure": rec["kind"], "samples": count,
                "mean_us": float(fields["mean"]) * 1e6 if fields.get("mean") else None,
                "stddev_us": float(fields["stddev"]) * 1e6 if fields.get("stddev") else None,
                "min_us": float(fields["min"]) * 1e6 if fields.get("min") else None,
                "max_us": float(fields["max"]) * 1e6 if fields.get("max") else None,
                "deadline_misses": tail_info.get("deadline_misses"),
                "tail_samples_retained": len(tail_info.get("upper_tail_s", [])),
                "histogram_count_matches_rx_csv": (count == expected_count) if expected_count is not None else None,
                "source_sca": str(sca.relative_to(ROOT)),
            })
        if ix % 50 == 0:
            print(f"processed {ix}/{len(rows)} frozen runs", flush=True)

    if files_missing:
        raise RuntimeError(f"Missing/nonunique compressed SCA files: {len(files_missing)}")
    out_csv = OUT / "per_execution_latency_variability.csv"
    fields = list(output[0])
    with out_csv.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader(); w.writerows(output)

    grouped = defaultdict(list)
    for r in output:
        if r["samples"] and r["stddev_us"] is not None:
            grouped[(r["paper_treatment"], r["load"], r["alignment"], r["flow"], r["receiver"], r["measure"])].append(r)
    summaries = []
    for key, group in sorted(grouped.items()):
        vals = [x["stddev_us"] for x in group]
        summaries.append({"paper_treatment": key[0], "load": key[1], "alignment": key[2],
                          "flow": key[3], "receiver": key[4], "measure": key[5],
                          "runs_with_samples": len(group), "median_run_stddev_us": statistics.median(vals),
                          "min_run_stddev_us": min(vals), "max_run_stddev_us": max(vals),
                          "median_sample_count": statistics.median(x["samples"] for x in group),
                          "all_histogram_counts_match_rx_csv": all(x["histogram_count_matches_rx_csv"] for x in group)})
    summary_csv = OUT / "latency_variability_summary.csv"
    with summary_csv.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(summaries[0]))
        w.writeheader(); w.writerows(summaries)

    pair_groups = defaultdict(dict)
    for r in output:
        key = (r["load"], r["alignment"], r["seed"], r["flow"], r["receiver"], r["measure"])
        pair_groups[key][r["paper_treatment"]] = r
    pairs = []
    for key, tr in sorted(pair_groups.items()):
        a, b = tr.get("C2"), tr.get("C3")
        if not (a and b):
            continue
        same_calendar = a["calendar_signature"] == b["calendar_signature"]
        pairs.append({"load": key[0], "alignment": key[1], "seed": key[2], "flow": key[3],
                      "receiver": key[4], "measure": key[5], "calendar_paired": same_calendar,
                      "C2_stddev_us": a["stddev_us"], "C3_stddev_us": b["stddev_us"],
                      "C3_minus_C2_stddev_us": (b["stddev_us"] - a["stddev_us"])
                      if a["stddev_us"] is not None and b["stddev_us"] is not None else None,
                      "C2_samples": a["samples"], "C3_samples": b["samples"]})
    pair_csv = OUT / "paired_C2_C3_latency_variability.csv"
    if pairs:
        with pair_csv.open("w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=list(pairs[0]))
            w.writeheader(); w.writerows(pairs)

    manifest = {
        "created_at": "2026-11-12",
        "analysis_cutoff": "2026-10-27T16:43:14-03:00",
        "source_metrics": str(METRICS.relative_to(ROOT)), "source_metrics_sha256": sha256(METRICS),
        "C4_cutoff_manifest": str(C4_CUTOFF.relative_to(ROOT)), "C4_cutoff_sha256": sha256(C4_CUTOFF),
        "included_historical_runs": dict(counts), "paper_treatment_mapping": PAPER_NAME,
        "run_unit": "one row of per-run distribution statistics; executions, not packets, are the comparison unit",
        "latency_scope": "received packets whose CreationTimeTag falls in [1,31) s; histogram emitted by CatalogUdpApp only for this measured cohort",
        "image_scope": "completed images whose availability time falls in [1,31) s; incomplete images are absent from completion-latency histogram and must be reported as misses separately",
        "jitter_interpretation": "OMNeT++ histogram mean/stddev/min/max describe the per-run delay distribution, not order-dependent packet-to-packet IPDV; sample order was discarded when raw vectors were compacted",
        "histogram_count_mismatches": len(count_mismatches), "count_mismatch_examples": count_mismatches[:20],
        "missing_scalar_files": files_missing,
        "outputs": {p.name: sha256(p) for p in (out_csv, summary_csv, pair_csv) if p.exists()},
        "paired_C2_C3_rows": len(pairs),
        "paired_C2_C3_calendar_mismatches": sum(not p["calendar_paired"] for p in pairs),
        "regeneration_command": "python3 simulations/analysis/icit_latency_variability_audit_2026-11-12/extract_latency_histograms.py",
        "script_sha256": sha256(Path(__file__).resolve()),
        "audit_sha256": sha256(OUT / "audit.md"),
        "readme_sha256": sha256(OUT / "README.md"),
        "pcap_inventory": {"search_scope": "repository excluding .git and .venv",
                           "pcap_files_found": 0,
                           "recordPcap_setting_found": "simulations/tsn_validation/mc07_frame_preemption/mc07.ini (unrelated validation only)"},
        "later_unvalidated_raw_vector_note": {"execution_id": "C4_L2_A1_seed1004",
            "in_frozen_cutoff": False, "ledger_row_present": False,
            "checkpoint_label": "active at 100% when inspected; child PID absent",
            "raw_vector_bytes": 7855428023,
            "interpretation": "excluded; may permit separate packet-sequence analysis only after technical validation"},
    }
    (OUT / "audit_manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"runs": dict(counts), "histogram_rows": len(output),
                      "count_mismatches": len(count_mismatches), "missing_sca": len(files_missing),
                      "paired_rows": len(pairs), "calendar_mismatches": manifest["paired_C2_C3_calendar_mismatches"],
                      "outputs": manifest["outputs"]}, indent=2))


if __name__ == "__main__":
    main()
