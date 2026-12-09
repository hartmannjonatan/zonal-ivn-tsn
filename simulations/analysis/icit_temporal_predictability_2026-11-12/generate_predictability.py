#!/usr/bin/env python3
"""Regenerate jitter-adjacent diagnostics from frozen ICIT publication CSVs.

This script only reads derived CSVs in the frozen publication-assets directory.
It does not access live campaign outputs or launch simulations.
"""
from __future__ import annotations

import csv
import gzip
import hashlib
import json
import math
from collections import defaultdict
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.lines import Line2D

ROOT = Path(__file__).resolve().parents[3]
SRC = ROOT / "simulations/analysis/icit2027_publication_assets_2026-10-27"
OUT = Path(__file__).resolve().parent
CRITICAL = SRC / "fig2_critical_latency_runs.csv"
CAMERAS = SRC / "fig1_camera_runs.csv"
CUTOFF = "2026-10-27T16:43:14-03:00"
LABELS = {
    "C0": "C0 — SP",
    "C1": "C1 — pre-shaping",
    "C2": "C2 — calibrated CBS (historical C3)",
    "C3": "C3 — CBS/TAS (historical C4)",
}
COLORS = {"C0": "#3b6fb6", "C1": "#e08b25", "C2": "#4e9a51", "C3": "#9b59a6"}
MARKERS = {"L0": "o", "L1": "s", "L2": "^"}


def sha(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def read_csv(path: Path):
    with path.open(newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def write_csv(path: Path, rows, fields):
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        w.writerows(rows)


def quantile(values, p):
    vals = sorted(float(x) for x in values)
    if not vals:
        return float("nan")
    pos = (len(vals) - 1) * p
    lo = int(pos)
    hi = min(lo + 1, len(vals) - 1)
    return vals[lo] + (vals[hi] - vals[lo]) * (pos - lo)


def summarize(rows, keys, fields):
    buckets = defaultdict(list)
    for row in rows:
        buckets[tuple(row[k] for k in keys)].append(row)
    out = []
    for key, group in sorted(buckets.items()):
        item = dict(zip(keys, key))
        item["n_runs"] = len(group)
        for field in fields:
            values = [float(r[field]) for r in group]
            item[f"{field}_median"] = quantile(values, .5)
            item[f"{field}_q25"] = quantile(values, .25)
            item[f"{field}_q75"] = quantile(values, .75)
            item[f"{field}_iqr"] = item[f"{field}_q75"] - item[f"{field}_q25"]
        out.append(item)
    return out


def make_rows():
    crit = read_csv(CRITICAL)
    by_exec_group = defaultdict(list)
    flow_rows = []
    for r in crit:
        p99 = float(r["p99_latency_us"])
        mx = float(r["max_latency_us"])
        item = {
            "article_treatment": r["article_treatment"],
            "historical_treatment": r["historical_treatment"],
            "execution_id": r["execution_id"],
            "load": r["load"], "alignment": r["alignment"], "seed": r["seed"],
            "calendar_signature": r["calendar_signature"], "flow": r["flow"],
            "receiver": r["receiver"], "p99_us": p99, "max_us": mx,
            "upper_tail_excess_us": mx - p99,
            "deadline_us": float(r["deadline_us"]),
            "deadline_misses_including_losses": r["deadline_misses_including_losses"],
            "lost_packets": r["lost_packets"], "received_packets": r["received_packets"],
        }
        flow_rows.append(item)
        if r["flow"] in {"F06", "F07"}:
            family = "radars_F06_F07"
        elif r["flow"] in {"F08", "F09", "F10"}:
            family = "brakes_F08_F10"
        else:
            continue
        key = (r["article_treatment"], r["historical_treatment"], r["execution_id"],
               r["load"], r["alignment"], r["seed"], r["calendar_signature"], family)
        by_exec_group[key].append(item)

    group_rows = []
    for key, flows in sorted(by_exec_group.items()):
        tr, hist, execid, load, align, seed, cal, family = key
        # These are separate worst-flow summaries. Their difference is not
        # presented as the tail spread of a single packet population.
        group_rows.append({
            "article_treatment": tr, "historical_treatment": hist,
            "execution_id": execid, "load": load, "alignment": align,
            "seed": seed, "calendar_signature": cal, "flow_family": family,
            "n_flows": len(flows),
            "max_flow_p99_us": max(x["p99_us"] for x in flows),
            "max_flow_observed_max_us": max(x["max_us"] for x in flows),
            "max_flow_upper_tail_excess_us": max(x["upper_tail_excess_us"] for x in flows),
            "worst_flow_p99_id": max(flows, key=lambda x: x["p99_us"])["flow"],
            "worst_flow_tail_excess_id": max(flows, key=lambda x: x["upper_tail_excess_us"])["flow"],
            "deadline_us": min(x["deadline_us"] for x in flows),
        })

    cams = read_csv(CAMERAS)
    camera_rows = []
    for r in cams:
        p99 = float(r["p99_image_completion_ms_complete_only"])
        mx = float(r["max_image_completion_ms_complete_only"])
        camera_rows.append({
            "article_treatment": r["article_treatment"],
            "historical_treatment": r["historical_treatment"],
            "execution_id": r["execution_id"], "load": r["load"],
            "alignment": r["alignment"], "seed": r["seed"],
            "calendar_signature": r["calendar_signature"], "flow": r["flow"],
            "offered_images": r["offered_images"], "complete_images": r["complete_images"],
            "incomplete_images": r["incomplete_images"],
            "completion_fraction": r["image_completion_fraction"],
            "p99_complete_image_ms": p99, "max_complete_image_ms": mx,
            "upper_tail_excess_complete_image_ms": mx - p99,
            "deadline_ms": r["deadline_ms"],
            "note": "p99/max conditioned on complete images; not packet jitter",
        })
    return flow_rows, group_rows, camera_rows


def plot_tail_scatter(group_rows):
    plt.rcParams.update({"font.size": 8.2, "axes.labelsize": 8.5,
                         "legend.fontsize": 7.2, "xtick.labelsize": 7.5,
                         "ytick.labelsize": 7.5, "pdf.fonttype": 42,
                         "svg.fonttype": "none"})
    fig, axs = plt.subplots(1, 2, figsize=(7.1, 3.75))
    panels = [("radars_F06_F07", "(a) Radar flows F06/F07"),
              ("brakes_F08_F10", "(b) Brake flows F08–F10")]
    for ax, (family, title) in zip(axs, panels):
        selected = [r for r in group_rows if r["flow_family"] == family and
                    r["alignment"] == "A0" and r["load"] in {"L0", "L1", "L2"}]
        for treatment in ["C0", "C1", "C2", "C3"]:
            for load in ["L0", "L1", "L2"]:
                rows = [r for r in selected if r["article_treatment"] == treatment and r["load"] == load]
                if not rows:
                    continue
                xs = [float(r["max_flow_p99_us"]) for r in rows]
                ys = [float(r["max_flow_upper_tail_excess_us"]) for r in rows]
                ax.scatter(xs, ys, s=16, alpha=.28, c=COLORS[treatment],
                           marker=MARKERS[load], linewidths=0,
                           rasterized=True, zorder=2)
                xm, ym = quantile(xs, .5), quantile(ys, .5)
                xerr = [[xm - quantile(xs, .25)], [quantile(xs, .75) - xm]]
                yerr = [[ym - quantile(ys, .25)], [quantile(ys, .75) - ym]]
                ax.errorbar([xm], [ym], xerr=xerr, yerr=yerr, fmt=MARKERS[load],
                            ms=5.8, mfc=COLORS[treatment], mec="black", mew=.45,
                            ecolor=COLORS[treatment], elinewidth=.9, capsize=2.2,
                            zorder=4)
        ax.set_title(title, loc="left", fontsize=8.7, fontweight="semibold")
        ax.set_xlabel("Worst flow-level p99 in run (µs)")
        ax.set_ylabel("Largest flow-specific (max − p99) (µs)")
        ax.grid(True, color="#dddddd", linewidth=.55, zorder=0)
        if family == "radars_F06_F07":
            ax.axvline(100, ls="--", lw=1, color="#333333")
            ax.text(101, ax.get_ylim()[1]*.93, "100-µs deadline", fontsize=7, rotation=90,
                    va="top", color="#333333")
        else:
            ax.axvline(100, ls="--", lw=1, color="#333333")
            ax.text(101, ax.get_ylim()[1]*.93, "100-µs deadline", fontsize=7, rotation=90,
                    va="top", color="#333333")
    treatment_handles = [Line2D([0],[0],marker="o",color="none",markerfacecolor=COLORS[t],
                                markeredgecolor="black",markersize=6,label=LABELS[t])
                         for t in ["C0","C1","C2","C3"]]
    load_handles = [Line2D([0],[0],marker=MARKERS[l],color="#444",linestyle="none",
                           markersize=5,label=l) for l in ["L0","L1","L2"]]
    fig.legend(handles=treatment_handles, loc="lower center", ncol=4,
               frameon=False, bbox_to_anchor=(.5, .105), columnspacing=1.0, handletextpad=.35)
    fig.legend(handles=load_handles, loc="lower center", ncol=3,
               frameon=False, bbox_to_anchor=(.5, .025), columnspacing=1.0, handletextpad=.35,
               title="Load marker", title_fontsize=7)
    fig.subplots_adjust(left=.095, right=.985, top=.90, bottom=.29, wspace=.30)
    for ext in ("pdf", "svg", "png"):
        fig.savefig(OUT / f"fig_latency_tail_concentration.{ext}",
                    dpi=400, bbox_inches="tight")
    plt.close(fig)


def plot_tail_spread(group_rows):
    plt.rcParams.update({"font.size": 8.2, "axes.labelsize": 8.5,
                         "legend.fontsize": 7.4, "xtick.labelsize": 7.5,
                         "ytick.labelsize": 7.5, "pdf.fonttype": 42,
                         "svg.fonttype": "none"})
    fig, axs = plt.subplots(1, 2, figsize=(7.1, 3.55), sharey=False)
    panels = [("radars_F06_F07", "(a) Radar flows F06/F07"),
              ("brakes_F08_F10", "(b) Brake flows F08–F10")]
    xbase = {"L0": 0, "L1": 1, "L2": 2}
    offsets = {"C0": -.27, "C1": -.09, "C2": .09, "C3": .27}
    for ax, (family, title) in zip(axs, panels):
        selected = [r for r in group_rows if r["flow_family"] == family and
                    r["alignment"] == "A0" and r["load"] in {"L0", "L1", "L2"}]
        for treatment in ["C0", "C1", "C2", "C3"]:
            for load in ["L0", "L1", "L2"]:
                rows = [r for r in selected if r["article_treatment"] == treatment and r["load"] == load]
                if not rows:
                    continue
                x = xbase[load] + offsets[treatment]
                ys = [float(r["max_flow_upper_tail_excess_us"]) for r in rows]
                # Small deterministic horizontal jitter prevents repeated run values hiding each other.
                spread = .055
                xs = [x + (i - (len(rows)-1)/2) * (2*spread/max(len(rows)-1,1)) for i in range(len(rows))]
                ax.scatter(xs, ys, s=13, alpha=.27, c=COLORS[treatment], marker="o",
                           linewidths=0, rasterized=True, zorder=2)
                med = quantile(ys,.5)
                ax.plot([x-.055,x+.055],[med,med],color=COLORS[treatment],lw=2.0,zorder=4)
        ax.set_title(title, loc="left", fontsize=8.7, fontweight="semibold")
        ax.set_xticks([0,1,2], ["L0","L1","L2"])
        ax.set_xlabel("Workload")
        ax.set_ylabel("Largest flow-specific max − p99 (µs)")
        ax.grid(axis="y", color="#dddddd", linewidth=.55, zorder=0)
    handles=[Line2D([0],[0],color=COLORS[t],lw=2,marker="o",markersize=4,label=LABELS[t])
             for t in ["C0","C1","C2","C3"]]
    fig.legend(handles=handles,loc="lower center",ncol=4,frameon=False,
               bbox_to_anchor=(.5,.04),columnspacing=1.1,handletextpad=.4)
    fig.subplots_adjust(left=.095,right=.985,top=.90,bottom=.22,wspace=.30)
    for ext in ("pdf","svg","png"):
        fig.savefig(OUT/f"fig_upper_tail_excess.{ext}",dpi=400,bbox_inches="tight")
    plt.close(fig)


def frozen_run_path(run):
    campaign = ROOT / "simulations/campaigns/p1-v2-official-2026-10"
    if run["article_treatment"] == "C3":
        base = campaign / "c4_official/results/C4/runs" / run["execution_id"]
    else:
        base = (campaign / "results/final" / run["historical_treatment"] /
                run["load"] / run["alignment"] / f"seed{run['seed']}" / run["execution_id"])
    matches = list(base.glob("**/latency_upper_tails.json.gz"))
    if len(matches) != 1:
        raise RuntimeError(f"expected one frozen tail artifact for {run['execution_id']}, found {len(matches)}")
    return matches[0]


def make_upper_tail_distribution():
    """Compute IQR inside the retained largest 1% latency sample for L0/A0."""
    frozen_manifest = json.loads((SRC / "analysis_manifest.json").read_text(encoding="utf-8"))
    expected = {(r["article_treatment"], r["execution_id"], r["flow"]): r
                for r in read_csv(CRITICAL)}
    rows, inputs = [], []
    for run in frozen_manifest["included_run_ids"]:
        if run["load"] != "L0" or run["alignment"] != "A0":
            continue
        path = frozen_run_path(run)
        with gzip.open(path, "rt", encoding="utf-8") as f:
            data = json.load(f)
        inputs.append({"execution_id": run["execution_id"],
                       "path": str(path.relative_to(ROOT)), "sha256": sha(path)})
        for flow in ("F06", "F07", "F08", "F09", "F10"):
            matching = [(k, v) for k, v in data.get("packet", {}).items() if k.split("/")[0] == flow]
            if len(matching) != 1:
                raise RuntimeError(f"expected one packet tail for {run['execution_id']} {flow}, found {len(matching)}")
            key, value = matching[0]
            tail = [float(x) * 1e6 for x in value["upper_tail_s"]]
            if not tail:
                raise RuntimeError(f"empty upper tail: {run['execution_id']} {flow}")
            n = int(value["sample_count"])
            # The retained upper-tail array begins at the nearest-rank p99.
            p99_tail = tail[0]
            max_tail = tail[-1]
            ref = expected[(run["article_treatment"], run["execution_id"], flow)]
            p99_csv = float(ref["p99_latency_us"])
            max_csv = float(ref["max_latency_us"])
            if abs(p99_tail - p99_csv) > 1e-5 or abs(max_tail - max_csv) > 1e-5:
                raise RuntimeError(f"tail CSV cross-check failed: {run['execution_id']} {flow}; "
                                   f"tail p99/max={p99_tail}/{max_tail}, CSV={p99_csv}/{max_csv}")
            rows.append({
                "article_treatment": run["article_treatment"],
                "historical_treatment": run["historical_treatment"],
                "execution_id": run["execution_id"], "load": run["load"],
                "alignment": run["alignment"], "seed": run["seed"],
                "calendar_signature": run["calendar_signature"], "flow": flow,
                "receiver_key": key, "latency_sample_count": n,
                "retained_upper_tail_count": len(tail),
                "upper_tail_q25_us": quantile(tail, .25),
                "upper_tail_median_us": quantile(tail, .5),
                "upper_tail_q75_us": quantile(tail, .75),
                "upper_tail_iqr_us": quantile(tail, .75) - quantile(tail, .25),
                "p99_latency_us_crosschecked": p99_tail,
                "max_latency_us_crosschecked": max_tail,
                "offered_packets": ref["offered_packets"],
                "received_packets": ref["received_packets"],
                "lost_packets": ref["lost_packets"],
                "deadline_misses_including_losses": ref["deadline_misses_including_losses"],
                "deadline_us": ref["deadline_us"],
            })
    summary = summarize(rows,
                        ["article_treatment", "historical_treatment", "load", "alignment", "flow"],
                        ["upper_tail_iqr_us", "p99_latency_us_crosschecked", "max_latency_us_crosschecked"])
    return rows, summary, inputs


def plot_upper_tail_heatmap(summary):
    treatments = ["C0", "C1", "C2", "C3"]
    flows = ["F06", "F07", "F08", "F09", "F10"]
    lookup = {(r["article_treatment"], r["flow"]): r for r in summary
              if r["load"] == "L0" and r["alignment"] == "A0"}
    values = [[float(lookup[(t, f)]["upper_tail_iqr_us_median"]) for t in treatments] for f in flows]
    fig, ax = plt.subplots(figsize=(6.5, 3.35))
    image = ax.imshow(values, cmap="YlGnBu", aspect="auto", vmin=0,
                      vmax=max(max(row) for row in values) or 1)
    ax.set_xticks(range(4), ["C0 · SP", "C1 · pre-shaping", "C2 · CBS", "C3 · CBS/TAS"])
    ax.set_yticks(range(5), ["F06 · radar", "F07 · radar", "F08 · brake", "F09 · brake", "F10 · brake"])
    ax.set_title("Within-run dispersion among the retained upper 1% of packet latencies\nL0/A0; 30 runs per treatment", loc="left", fontsize=9, pad=10)
    ax.set_xlabel("Article treatment (C2 = historical C3; C3 = historical C4)")
    ax.tick_params(axis="x", labelrotation=0, labelsize=7.6)
    ax.tick_params(axis="y", labelsize=8)
    for i, flow in enumerate(flows):
        for j, treatment in enumerate(treatments):
            r = lookup[(treatment, flow)]
            spread = float(r["upper_tail_iqr_us_median"])
            p99 = float(r["p99_latency_us_crosschecked_median"])
            color = "white" if spread > max(max(row) for row in values) * .54 else "#111111"
            p99_mark = "*" if p99 > 100 else ""
            ax.text(j, i, f"IQR {spread:.2f} µs\np99 {p99:.1f} µs{p99_mark}", ha="center", va="center",
                    color=color, fontsize=7.4)
    cbar = fig.colorbar(image, ax=ax, pad=.025, fraction=.045)
    cbar.set_label("Median per-run IQR within retained upper 1% (µs)", fontsize=7.5)
    fig.text(.5, .015,
             "* p99 exceeds the 100-µs deadline. Tail IQR measures concentration, not packet-to-packet jitter; "
             "miss/loss counts are retained in the CSV.",
             ha="center", va="bottom", fontsize=7)
    fig.subplots_adjust(left=.16, right=.91, top=.82, bottom=.19)
    for ext in ("pdf", "svg", "png"):
        fig.savefig(OUT / f"fig_upper_one_percent_iqr.{ext}", dpi=400, bbox_inches="tight")
    plt.close(fig)


def make_paired_tail(flow_rows):
    lookup = {}
    for r in flow_rows:
        if r["article_treatment"] in {"C2", "C3"}:
            lookup[(r["article_treatment"], r["flow"], r["load"], r["alignment"], r["seed"])] = r
    out = []
    for key in sorted((k[1:] for k in lookup if k[0] == "C2")):
        k2 = ("C2", *key)
        k3 = ("C3", *key)
        if k3 not in lookup:
            continue
        a, b = lookup[k2], lookup[k3]
        if a["calendar_signature"] != b["calendar_signature"]:
            continue
        out.append({
            "load": a["load"], "alignment": a["alignment"], "seed": a["seed"],
            "flow": a["flow"], "calendar_signature": a["calendar_signature"],
            "C2_historical_treatment": a["historical_treatment"],
            "C3_historical_treatment": b["historical_treatment"],
            "C2_p99_us": a["p99_us"], "C3_p99_us": b["p99_us"],
            "delta_C3_minus_C2_p99_us": float(b["p99_us"]) - float(a["p99_us"]),
            "C2_max_us": a["max_us"], "C3_max_us": b["max_us"],
            "delta_C3_minus_C2_max_us": float(b["max_us"]) - float(a["max_us"]),
            "C2_upper_tail_excess_us": a["upper_tail_excess_us"],
            "C3_upper_tail_excess_us": b["upper_tail_excess_us"],
            "delta_C3_minus_C2_upper_tail_excess_us": float(b["upper_tail_excess_us"]) - float(a["upper_tail_excess_us"]),
            "contrast_note": "full-policy contrast; not TAS-only",
        })
    return out


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    flow_rows, group_rows, camera_rows = make_rows()
    write_csv(OUT/"packet_flow_tail_metrics.csv", flow_rows, list(flow_rows[0]))
    write_csv(OUT/"critical_group_run_metrics.csv", group_rows, list(group_rows[0]))
    write_csv(OUT/"camera_image_tail_metrics.csv", camera_rows, list(camera_rows[0]))
    paired = make_paired_tail(flow_rows)
    write_csv(OUT/"paired_tail_metrics_C3_minus_C2.csv", paired, list(paired[0]))
    summary = summarize(group_rows,
                        ["article_treatment","historical_treatment","load","alignment","flow_family"],
                        ["max_flow_p99_us","max_flow_observed_max_us","max_flow_upper_tail_excess_us"])
    write_csv(OUT/"critical_group_summary.csv", summary, list(summary[0]))
    upper_rows, upper_summary, upper_inputs = make_upper_tail_distribution()
    write_csv(OUT/"upper_tail_distribution_runs.csv", upper_rows, list(upper_rows[0]))
    write_csv(OUT/"upper_tail_distribution_summary.csv", upper_summary, list(upper_summary[0]))
    plot_tail_scatter(group_rows)
    plot_tail_spread(group_rows)
    plot_upper_tail_heatmap(upper_summary)
    manifest = {
        "created_local": "2026-11-12",
        "source_cutoff": CUTOFF,
        "source_directory": str(SRC.relative_to(ROOT)),
        "source_files": {
            str(CRITICAL.relative_to(ROOT)): {"sha256": sha(CRITICAL), "rows": len(read_csv(CRITICAL))},
            str(CAMERAS.relative_to(ROOT)): {"sha256": sha(CAMERAS), "rows": len(read_csv(CAMERAS))},
            str((SRC/"analysis_manifest.json").relative_to(ROOT)): {"sha256": sha(SRC/"analysis_manifest.json")},
        },
        "article_to_historical_mapping": {"C0":"C0","C1":"C1","C2":"C3","C3":"C4"},
        "metric_definition": "per-flow upper-tail excess = observed maximum latency - exact per-run nearest-rank p99; group metric = maximum flow-specific excess within an execution",
        "interpretation_limit": "upper-tail concentration proxy, not packet-to-packet jitter, inter-arrival jitter, or deterministic guarantee; C2-C3 is a full-policy contrast",
        "upper_tail_distribution_input_artifacts": upper_inputs,
        "upper_tail_distribution_method": "for the frozen L0/A0 runs, compute per-run IQR of the retained largest 1% packet latency samples for F06-F10; cross-check the first retained tail value against the exact published p99 and the last against the published maximum",
        "outputs": ["packet_flow_tail_metrics.csv","critical_group_run_metrics.csv","critical_group_summary.csv","camera_image_tail_metrics.csv","paired_tail_metrics_C3_minus_C2.csv","upper_tail_distribution_runs.csv","upper_tail_distribution_summary.csv","fig_upper_tail_excess.pdf","fig_upper_tail_excess.svg","fig_upper_tail_excess.png","fig_latency_tail_concentration.pdf","fig_latency_tail_concentration.svg","fig_latency_tail_concentration.png","fig_upper_one_percent_iqr.pdf","fig_upper_one_percent_iqr.svg","fig_upper_one_percent_iqr.png"],
    }
    manifest["generator_sha256"] = sha(Path(__file__))
    manifest["output_sha256"] = {
        name: sha(OUT/name) for name in manifest["outputs"]
    }
    manifest["regeneration_command"] = "MPLCONFIGDIR=/tmp/mpl-icit-jitter /home/jonatan/omnetpp/.venv/bin/python3 simulations/analysis/icit_temporal_predictability_2026-11-12/generate_predictability.py"
    (OUT/"analysis_manifest.json").write_text(json.dumps(manifest,indent=2)+"\n",encoding="utf-8")


if __name__ == "__main__":
    main()
