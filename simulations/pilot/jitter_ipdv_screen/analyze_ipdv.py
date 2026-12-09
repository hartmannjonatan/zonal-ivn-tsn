#!/usr/bin/env python3
"""Stream selected OMNeT++ result vectors into per-run IPDV summaries."""
from __future__ import annotations

import csv
import gzip
import json
import itertools
import math
import statistics
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
OUT = HERE / "results_ipdv_v4"
WARMUP_S, MEASUREMENT_END_S = 1.0, 11.0
EXPECTED_FLOWS = {2, 5, 6, 7, 8, 9, 10}


def open_text(path: Path):
    return gzip.open(path, "rt", encoding="utf-8", errors="replace") if path.suffix == ".gz" else path.open("rt", encoding="utf-8", errors="replace")


def percentile(values: list[float], p: float) -> float | None:
    if not values:
        return None
    xs = sorted(values)
    pos = (len(xs) - 1) * p
    lo = math.floor(pos); hi = math.ceil(pos)
    return xs[lo] if lo == hi else xs[lo] + (xs[hi] - xs[lo]) * (pos - lo)


def selected_module(module: str) -> bool:
    return any(module.endswith(suffix) for suffix in (
        ".HPC.app[1]", ".HPC.app[4]", ".HPC.app[5]", ".HPC.app[6]",
        ".BRAKE1.app[0]", ".BRAKE2.app[0]", ".BRAKE3.app[0]"))


def read_packet_metrics(run_dir: Path, flow: int) -> dict:
    def one(role: str) -> dict:
        candidates = list(run_dir.glob(f"F{flow}-*-{role}.csv"))
        if not candidates:
            return {}
        with candidates[0].open(newline="", encoding="utf-8") as stream:
            return next(csv.DictReader(stream), {})
    tx, rx = one("tx"), one("rx")
    if not tx or not rx:
        return {}
    offered, received = int(tx.get("measured_packets") or 0), int(rx.get("measured_packets") or 0)
    offered_images, completed_images = int(tx.get("measured_images") or 0), int(rx.get("completed_images") or 0)
    return {
        "offered_packets": offered, "received_packets": received,
        "lost_packets_by_source_receiver_count": max(0, offered-received),
        "packet_loss_fraction": max(0, offered-received)/offered if offered else None,
        "deadline_misses_received": rx.get("deadline_misses", ""),
        "receiver_max_latency_s": rx.get("max_latency", ""),
        "offered_images": offered_images if flow in (2, 5) else "",
        "completed_images": completed_images if flow in (2, 5) else "",
        "incomplete_images_by_count": max(0, offered_images-completed_images) if flow in (2, 5) else "",
        "image_deadline_misses": rx.get("image_deadline_misses", "") if flow in (2, 5) else "",
        "duplicates_or_reorder": rx.get("duplicates_or_reorder", ""),
    }


def summarize_vec(path: Path) -> list[dict]:
    definitions: dict[int, tuple[str, str]] = {}
    # module -> event number -> signal values; each selected packet contributes
    # exactly two samples and the pilot duration keeps this bounded per run.
    samples: dict[str, dict[int, dict[str, tuple[float, float]]]] = {}
    with open_text(path) as stream:
        for line in stream:
            if line.startswith("vector "):
                parts = line.split()
                if len(parts) >= 4:
                    vid = int(parts[1]); module = parts[2]; metric = parts[3]
                    if selected_module(module) and (metric.startswith("latency:") or metric.startswith("packetSequenceForJitter:")):
                        definitions[vid] = (module, metric.split(":", 1)[0])
                continue
            if not line or not line[0].isdigit():
                continue
            parts = line.split()
            if len(parts) < 4:
                continue
            try:
                vid = int(parts[0]); event = int(parts[1]); simtime = float(parts[2]); value = float(parts[3])
            except ValueError:
                continue
            definition = definitions.get(vid)
            if not definition:
                continue
            module, metric = definition
            samples.setdefault(module, {}).setdefault(event, {})[metric] = (simtime, value)

    result = []
    for module, by_event in samples.items():
        packet_rows = []
        unmatched_seq = unmatched_latency = time_mismatch = 0
        for event, values in by_event.items():
            seq_item, lat_item = values.get("packetSequenceForJitter"), values.get("latency")
            if seq_item is None:
                unmatched_latency += int(lat_item is not None); continue
            if lat_item is None:
                unmatched_seq += 1; continue
            if abs(seq_item[0] - lat_item[0]) > 1e-12:
                time_mismatch += 1
            # Vectors may include warm-up/drain records. Use only the declared
            # half-open measurement window [1,11) s.
            if WARMUP_S <= lat_item[0] < MEASUREMENT_END_S:
                packet_rows.append((int(round(seq_item[1])), lat_item[0], lat_item[1], event))
        packet_rows.sort(key=lambda x: x[0])
        seq_to_delay = {}
        duplicates = 0
        for seq, rx_time, delay, event in packet_rows:
            if seq in seq_to_delay:
                duplicates += 1
            else:
                seq_to_delay[seq] = (rx_time, delay, event)
        ordered = sorted(seq_to_delay.items())
        ipdv = []
        sequence_gaps = 0
        reorders = 0
        for i in range(1, len(ordered)):
            prev_seq, prev = ordered[i-1]; seq, cur = ordered[i]
            gap = seq - prev_seq - 1
            sequence_gaps += max(0, gap)
            if gap == 0:
                ipdv.append(cur[1] - prev[1])
        arrival_sorted = sorted(packet_rows, key=lambda x: x[3])
        highest = -1
        for seq, _, _, _ in arrival_sorted:
            if seq < highest:
                reorders += 1
            highest = max(highest, seq)
        # Map module identity to catalog flow without inferring from packet count.
        node_app_to_flow = {"HPC.app[1]": 2, "HPC.app[4]": 5, "HPC.app[5]": 6, "HPC.app[6]": 7,
                            "BRAKE1.app[0]": 8, "BRAKE2.app[0]": 9, "BRAKE3.app[0]": 10}
        flow = next(fid for suffix, fid in node_app_to_flow.items() if module.endswith(suffix))
        result.append({"flow": flow, "receiver_module": module, "rx_samples": len(packet_rows),
            "unique_sequences": len(ordered), "sequence_gaps_between_observed_samples": sequence_gaps,
            "reordered_packets": reorders, "duplicate_sequence_samples": duplicates,
            "unmatched_sequence_samples": unmatched_seq, "unmatched_latency_samples": unmatched_latency,
            "same_event_timestamp_mismatches": time_mismatch, "adjacent_sequence_ipdv_samples": len(ipdv),
            "ipdv_mean_signed_us": statistics.fmean(ipdv)*1e6 if ipdv else None,
            "ipdv_abs_p50_us": percentile([abs(x)*1e6 for x in ipdv], .50),
            "ipdv_abs_p95_us": percentile([abs(x)*1e6 for x in ipdv], .95),
            "ipdv_abs_p99_us": percentile([abs(x)*1e6 for x in ipdv], .99),
            "ipdv_abs_max_us": max((abs(x)*1e6 for x in ipdv), default=None),
            "oneway_latency_p50_us": percentile([x[1]*1e6 for x in packet_rows], .50),
            "oneway_latency_p99_us": percentile([x[1]*1e6 for x in packet_rows], .99),
            "oneway_latency_max_us": max((x[1]*1e6 for x in packet_rows), default=None)})
    return result


def main() -> None:
    ledger_path = OUT / "ledger.jsonl"
    if not ledger_path.is_file():
        raise SystemExit("pilot has no completed runs yet")
    ledgers = [json.loads(x) for x in ledger_path.read_text().splitlines() if x.strip()]
    summaries = []
    for row in ledgers:
        # result_dir is project-relative; normalize against repository root.
        run_dir = ROOT / row["result_dir"]
        vectors = list(run_dir.glob("*.vec.gz")) + list(run_dir.glob("*.vec"))
        if len(vectors) != 1:
            raise RuntimeError(f"expected exactly one result vector for {row['execution_id']}, found {len(vectors)}")
        packet_rows = summarize_vec(vectors[0])
        found_flows = {int(item["flow"]) for item in packet_rows}
        missing_flows = sorted(EXPECTED_FLOWS - found_flows)
        if missing_flows:
            raise RuntimeError(f"{row['execution_id']}: no paired sequence/latency vectors for flows {missing_flows}; refusing an empty or partial jitter result")
        app_dir = next((p for p in run_dir.iterdir() if p.is_dir() and p.name.endswith("-0")), None)
        if app_dir is None:
            raise RuntimeError(f"application receiver summaries missing: {run_dir}")
        for item in packet_rows:
            item.update({"treatment": row["treatment"], "historical_treatment": row["historical_treatment"],
                         "seed": row["seed"], "load": row["load"], "alignment": row["alignment"],
                         "execution_id": row["execution_id"], "calendar_sha256": row["calendar_sha256"]})
            traffic_metrics = read_packet_metrics(app_dir, item["flow"])
            if not traffic_metrics:
                raise RuntimeError(f"source/receiver counters missing for {row['execution_id']} F{item['flow']}")
            item.update(traffic_metrics)
            summaries.append(item)
    if not summaries:
        raise RuntimeError("completed ledger runs contain no measured sequence/latency samples; no IPDV report was written")
    columns = list(summaries[0]) if summaries else []
    outpath = OUT / "ipdv_per_run_flow.csv"
    with outpath.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=columns); writer.writeheader(); writer.writerows(summaries)

    groups = {}
    for row in summaries:
        groups.setdefault((row["treatment"], int(row["flow"])), []).append(row)
    group_summary = []
    for (treatment, flow), rows in sorted(groups.items()):
        entry = {"treatment": treatment, "flow": flow, "n_runs": len(rows),
                 "seeds": ";".join(str(r["seed"]) for r in sorted(rows, key=lambda z: int(z["seed"]))) }
        for metric in ("ipdv_abs_p95_us", "ipdv_abs_p99_us", "oneway_latency_p99_us"):
            values = [float(r[metric]) for r in rows if r.get(metric) not in (None, "")]
            entry[metric+"_median_across_runs"] = statistics.median(values) if values else None
            entry[metric+"_min_across_runs"] = min(values) if values else None
            entry[metric+"_max_across_runs"] = max(values) if values else None
        group_summary.append(entry)
    with (OUT / "ipdv_group_summary.csv").open("w", newline="", encoding="utf-8") as stream:
        fields = list(group_summary[0]) if group_summary else ["treatment", "flow", "n_runs", "seeds"]
        writer = csv.DictWriter(stream, fieldnames=fields); writer.writeheader(); writer.writerows(group_summary)

    # All paired contrasts are differences of run-level summaries within the
    # same seed/calendar, never packet-level pseudo-replicates.
    lookup = {(r["treatment"], int(r["seed"]), int(r["flow"])): r for r in summaries}
    baseline = "C0_SP"; paired = []
    treatment_names = sorted({r["treatment"] for r in summaries})
    for treatment, control in itertools.combinations(treatment_names, 2):
        for seed in sorted({int(r["seed"]) for r in summaries}):
            for flow in sorted({int(r["flow"]) for r in summaries}):
                left, right = lookup.get((treatment, seed, flow)), lookup.get((control, seed, flow))
                if not left or not right: continue
                paired.append({"treatment": treatment, "control": control, "seed": seed, "flow": flow,
                    "calendar_matched": left["calendar_sha256"] == right["calendar_sha256"],
                    "delta_ipdv_abs_p95_us": float(left["ipdv_abs_p95_us"])-float(right["ipdv_abs_p95_us"])
                        if left["ipdv_abs_p95_us"] is not None and right["ipdv_abs_p95_us"] is not None else None,
                    "delta_ipdv_abs_p99_us": float(left["ipdv_abs_p99_us"])-float(right["ipdv_abs_p99_us"])
                        if left["ipdv_abs_p99_us"] is not None and right["ipdv_abs_p99_us"] is not None else None})
    with (OUT / "paired_ipdv_deltas.csv").open("w", newline="", encoding="utf-8") as stream:
        fields = list(paired[0]) if paired else ["treatment", "control", "seed", "flow", "calendar_matched", "delta_ipdv_abs_p95_us", "delta_ipdv_abs_p99_us"]
        writer = csv.DictWriter(stream, fieldnames=fields); writer.writeheader(); writer.writerows(paired)
    paired_groups = {}
    for row in paired:
        paired_groups.setdefault((row["treatment"], row["control"], int(row["flow"])), []).append(row)
    paired_summary = []
    for (treatment, control, flow), rows in sorted(paired_groups.items()):
        item = {"treatment": treatment, "control": control, "flow": flow, "n_paired_runs": len(rows),
                "matched_seeds": ";".join(str(r["seed"]) for r in sorted(rows, key=lambda z: int(z["seed"]))) }
        for metric in ("delta_ipdv_abs_p95_us", "delta_ipdv_abs_p99_us"):
            values = [float(r[metric]) for r in rows if r.get(metric) not in (None, "")]
            item[metric+"_median"] = statistics.median(values) if values else None
            item[metric+"_min"] = min(values) if values else None
            item[metric+"_max"] = max(values) if values else None
            item[metric+"_negative_deltas"] = sum(x < 0 for x in values)
        paired_summary.append(item)
    with (OUT / "ipdv_paired_summary.csv").open("w", newline="", encoding="utf-8") as stream:
        fields = list(paired_summary[0]) if paired_summary else ["treatment", "control", "flow", "n_paired_runs", "matched_seeds"]
        writer = csv.DictWriter(stream, fieldnames=fields); writer.writeheader(); writer.writerows(paired_summary)
    if any(not x["calendar_matched"] for x in paired):
        raise RuntimeError("paired treatment calendars differ; refusing paired summaries")
    manifest = {"metric": "signed one-way-delay difference between adjacent source sequence numbers received",
        "measurement_window_s": [WARMUP_S, MEASUREMENT_END_S],
        "absolute_percentiles": "per run and flow, among adjacent-sequence samples with both endpoints received; linear interpolation (Hyndman-Fan type 7)",
        "experimental_unit": "one simulation run/seed", "runs": len(ledgers), "run_flow_rows": len(summaries),
        "calendar_paired_deltas": sum(bool(x["calendar_matched"]) for x in paired),
        "limitations": ["short L0/A0 exploratory screen", "packet losses remove IPDV pairs and are reported separately",
                       "not a deterministic guarantee; no extension to untested cells"]}
    (OUT / "analysis_manifest.json").write_text(json.dumps(manifest, indent=2, sort_keys=True)+"\n")
    print(f"Wrote {outpath.relative_to(HERE)} and paired_ipdv_deltas.csv from {len(ledgers)} runs")


if __name__ == "__main__":
    main()
