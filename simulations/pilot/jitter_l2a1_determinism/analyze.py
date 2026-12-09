#!/usr/bin/env python3
"""Reprocess the short L2/A1 IPDV pilot; reads results only, starts no simulation."""
from __future__ import annotations

import csv
import gzip
import itertools
import json
import math
import statistics
from pathlib import Path

HERE=Path(__file__).resolve().parent; ROOT=HERE.parents[2]; OUT=HERE/"results"
TREATMENTS=("SP_sync","Preshaping_sync","CBS_reduction11_sync","D3_noTAS","D3_TAS")
FLOWS={2:"HPC.app[1]",5:"HPC.app[4]",6:"HPC.app[5]",7:"HPC.app[6]",8:"BRAKE1.app[0]",9:"BRAKE2.app[0]",10:"BRAKE3.app[0]"}
START,END=1.0,11.0

def percentile(values:list[float],p:float):
    if not values:return None
    s=sorted(values); x=(len(s)-1)*p; lo=math.floor(x); hi=math.ceil(x)
    return s[lo] if lo==hi else s[lo]+(s[hi]-s[lo])*(x-lo)

def opener(path:Path):
    return gzip.open(path,"rt",encoding="utf-8",errors="replace") if path.suffix==".gz" else path.open("r",encoding="utf-8",errors="replace")

def vec_metrics(path:Path):
    defs={}; per_module={};
    with opener(path) as f:
        for line in f:
            if line.startswith("vector "):
                a=line.split()
                if len(a)>=4:
                    module,stat=a[2],a[3].split(":",1)[0]
                    flow=next((fid for fid,suf in FLOWS.items() if module.endswith(suf)),None)
                    if flow is not None and stat in ("latency","packetSequenceForJitter"):
                        defs[int(a[1])]=(module,flow,stat)
                continue
            if not line or not line[0].isdigit():continue
            a=line.split()
            if len(a)<4:continue
            try:vid,event,simtime,value=int(a[0]),int(a[1]),float(a[2]),float(a[3])
            except ValueError:continue
            definition=defs.get(vid)
            if definition is None:continue
            module,flow,stat=definition
            if START<=simtime<END:
                per_module.setdefault((module,flow),{}).setdefault(event,{})[stat]=(simtime,value)
    out={}; samples=[]
    for (module,flow),events in per_module.items():
        pairs=[]; unpaired=0
        for event,data in events.items():
            seq=data.get("packetSequenceForJitter"); lat=data.get("latency")
            if seq is None or lat is None:unpaired+=1;continue
            if abs(seq[0]-lat[0])>1e-12:raise RuntimeError(f"same-event vector timestamp mismatch in {path.name}, {module}")
            pairs.append((int(round(seq[1])),lat[1],event,lat[0]))
        pairs.sort(key=lambda x:(x[0],x[2])); by_seq={}; duplicates=0
        for seq,delay,event,rx_time in pairs:
            if seq in by_seq:duplicates+=1
            else:by_seq[seq]=(delay,event,rx_time)
        ordered=sorted(by_seq.items()); ipdv=[]; gaps=0
        for (s0,v0),(s1,v1) in zip(ordered,ordered[1:]):
            gap=s1-s0-1
            gaps+=max(0,gap)
            if gap==0:
                delta=v1[0]-v0[0];ipdv.append(delta)
                samples.append({"flow":flow,"receiver_module":module,"sequence_prev":s0,"sequence":s1,
                    "rx_time_s":v1[2],"ipdv_s":delta,"ipdv_abs_s":abs(delta)})
        delays=[x[1] for x in pairs]
        out[flow]={"flow":flow,"receiver_module":module,"latency_samples":len(pairs),
            "unique_sequences":len(ordered),"adjacent_sequence_ipdv_samples":len(ipdv),
            "sequence_gaps_between_received_samples":gaps,"duplicate_sequence_samples":duplicates,
            "unpaired_vector_events":unpaired,
            "ipdv_mean_signed_us":statistics.fmean(ipdv)*1e6 if ipdv else None,
            "ipdv_abs_p50_us":percentile([abs(x)*1e6 for x in ipdv],.50),
            "ipdv_abs_p95_us":percentile([abs(x)*1e6 for x in ipdv],.95),
            "ipdv_abs_p99_us":percentile([abs(x)*1e6 for x in ipdv],.99),
            "ipdv_abs_max_us":max((abs(x)*1e6 for x in ipdv),default=None),
            "oneway_latency_p50_us":percentile([x*1e6 for x in delays],.50),
            "oneway_latency_p99_us":percentile([x*1e6 for x in delays],.99),
            "oneway_latency_max_us":max((x*1e6 for x in delays),default=None)}
    return out,samples

def app_metrics(run_dir:Path,flow:int):
    def one(role:str):
        paths=list(run_dir.rglob(f"F{flow:02d}-*-{role}.csv"))
        if len(paths)!=1:raise RuntimeError(f"expected one F{flow:02d} {role} summary in {run_dir}, found {len(paths)}")
        with paths[0].open(newline="",encoding="utf-8") as f:return next(csv.DictReader(f),None)
    tx,rx=one("tx"),one("rx")
    if tx is None or rx is None:raise RuntimeError(f"empty F{flow:02d} tx/rx summary in {run_dir}")
    offered=int(tx.get("measured_packets") or 0); received=int(rx.get("measured_packets") or 0)
    offered_images=int(tx.get("measured_images") or 0); complete_images=int(rx.get("completed_images") or 0)
    return {"offered_packets":offered,"received_packets":received,"missing_packets_by_endpoint_count":max(0,offered-received),
        "packet_loss_fraction":(max(0,offered-received)/offered if offered else None),
        "deadline_misses":rx.get("deadline_misses",""),"receiver_max_latency_s":rx.get("max_latency",""),
        "offered_images":offered_images if flow in (2,5) else "",
        "complete_images":complete_images if flow in (2,5) else "",
        "incomplete_images_by_count":max(0,offered_images-complete_images) if flow in (2,5) else "",
        "image_deadline_misses":rx.get("image_deadline_misses","") if flow in (2,5) else "",
        "duplicates_or_reorder":rx.get("duplicates_or_reorder","")}

def write_csv(path:Path,rows:list[dict]):
    if not rows:raise RuntimeError(f"no rows for {path.name}")
    fields=list(rows[0])
    with path.open("w",newline="",encoding="utf-8") as f:
        w=csv.DictWriter(f,fieldnames=fields);w.writeheader();w.writerows(rows)

def clock_summary(run:dict):
    path=ROOT/run["result_dir"]/"clock_precision.csv"
    if not path.is_file():raise RuntimeError(f"clock precision trace missing: {path}")
    names=("HPC","CSW","Z1.ZSW","Z2.ZSW","Z3.ZSW")
    periodic=corrections=total=0;max_raw={n:0 for n in names};scale=None
    with path.open(newline="",encoding="utf-8") as f:
        for row in csv.DictReader(f):
            total+=1;scale=int(row["simtime_scale_exp"])
            periodic+=row["record_kind"]=="periodic"
            corrections+=row["record_kind"]=="signal"
            for node in names:
                key=node+"_offset_from_HPC_raw"
                if row.get(key):max_raw[node]=max(max_raw[node],abs(int(row[key])))
    if scale is None:raise RuntimeError(f"empty clock precision trace: {path}")
    factor=10.0**scale*1e6
    return [{"execution_id":run["execution_id"],"treatment":run["treatment"],"seed":run["seed"],
        "calendar_sha256":run["calendar_sha256"],"rows":total,"periodic_samples":periodic,
        "clock_signal_events":corrections,"node":node,"max_abs_sampled_offset_us":max_raw[node]*factor,
        "simtime_scale_exp":scale,"continuous_conformance":"not_established"} for node in names]

def main():
    ledger_path=OUT/"ledger.jsonl"
    if not ledger_path.exists():raise SystemExit("No completed runs to analyze yet")
    ledger=[json.loads(x) for x in ledger_path.read_text().splitlines() if x.strip()]
    per=[];ipdv_count=0;clock_rows=[]
    for run in ledger:
        run_dir=ROOT/run["result_dir"]; vecs=list(run_dir.glob("*.vec.gz"))+list(run_dir.glob("*.vec"))
        if len(vecs)!=1:raise RuntimeError(f"{run['execution_id']}: expected one vector file; found {len(vecs)}")
        metrics,samples=vec_metrics(vecs[0]); missing=set(FLOWS)-set(metrics)
        if missing:raise RuntimeError(f"{run['execution_id']}: missing flows {sorted(missing)}")
        clock_rows.extend(clock_summary(run))
        if not samples:raise RuntimeError(f"{run['execution_id']}: no adjacent-sequence IPDV samples")
        for item in samples:item.update({"treatment":run["treatment"],"seed":run["seed"],"execution_id":run["execution_id"],"calendar_sha256":run["calendar_sha256"]})
        sample_dir=OUT/"ipdv_samples_by_execution";sample_dir.mkdir(exist_ok=True)
        sample_path=sample_dir/(run["execution_id"]+".csv.gz")
        with gzip.open(sample_path,"wt",newline="",encoding="utf-8",compresslevel=5) as f:
            writer=csv.DictWriter(f,fieldnames=list(samples[0]));writer.writeheader();writer.writerows(samples)
        ipdv_count+=len(samples)
        for flow,m in sorted(metrics.items()):
            row={"execution_id":run["execution_id"],"treatment":run["treatment"],"seed":run["seed"],"flow":flow,
                 "load":run["load"],"alignment":run["alignment"],"calendar_sha256":run["calendar_sha256"],**m,**app_metrics(run_dir,flow)}
            per.append(row)
    write_csv(OUT/"ipdv_per_run_flow.csv",per)
    write_csv(OUT/"clock_sampling_summary.csv",clock_rows)
    groups={}
    for row in per:groups.setdefault((row["treatment"],int(row["flow"])),[]).append(row)
    summary=[]
    for (tr,flow),rows in sorted(groups.items()):
        item={"treatment":tr,"flow":flow,"n_runs":len(rows),"seeds":";".join(str(x["seed"]) for x in sorted(rows,key=lambda z:int(z["seed"]))) }
        for metric in ("ipdv_abs_p95_us","ipdv_abs_p99_us","oneway_latency_p99_us","oneway_latency_max_us"):
            vals=[float(x[metric]) for x in rows if x.get(metric) not in (None,"")]
            item[metric+"_median_across_runs"]=statistics.median(vals) if vals else None
            item[metric+"_min_across_runs"]=min(vals) if vals else None;item[metric+"_max_across_runs"]=max(vals) if vals else None
        summary.append(item)
    write_csv(OUT/"ipdv_group_summary.csv",summary)
    lookup={(r["treatment"],int(r["seed"]),int(r["flow"])):r for r in per}; paired=[]
    for a,b in itertools.combinations((x[0] for x in TREATMENTS),2):
        for seed in sorted({int(x["seed"]) for x in per}):
            for flow in FLOWS:
                left,right=lookup.get((a,seed,flow)),lookup.get((b,seed,flow))
                if left is None or right is None:continue
                require_match=left["calendar_sha256"]==right["calendar_sha256"]
                for metric in ("ipdv_abs_p95_us","ipdv_abs_p99_us","oneway_latency_p99_us","oneway_latency_max_us"):
                    paired.append({"treatment_a":a,"treatment_b":b,"seed":seed,"flow":flow,"metric":metric,
                        "a_minus_b":float(left[metric])-float(right[metric]),"calendar_matched":require_match})
                paired[-4]["a_sequence_gaps"]=left["sequence_gaps_between_received_samples"];paired[-4]["b_sequence_gaps"]=right["sequence_gaps_between_received_samples"]
    write_csv(OUT/"paired_deltas.csv",paired)
    ps=[]
    for key,rows in itertools.groupby(sorted(paired,key=lambda x:(x["treatment_a"],x["treatment_b"],x["flow"],x["metric"])),key=lambda x:(x["treatment_a"],x["treatment_b"],x["flow"],x["metric"])):
        rows=list(rows);vals=[x["a_minus_b"] for x in rows]
        ps.append({"treatment_a":key[0],"treatment_b":key[1],"flow":key[2],"metric":key[3],"n_pairs":len(rows),
            "median_a_minus_b":statistics.median(vals),"min_a_minus_b":min(vals),"max_a_minus_b":max(vals),
            "n_negative":sum(x<0 for x in vals),"all_calendars_matched":all(x["calendar_matched"] for x in rows)})
    write_csv(OUT/"paired_summary.csv",ps)
    print(f"Analyzed {len(ledger)} executions, {len(per)} run-flow rows, {ipdv_count} adjacent-sequence IPDV samples.")
    print(f"Wrote per-run summaries, paired contrasts, clock sampling summary, and compressed per-execution IPDV samples under {OUT}.")

if __name__=="__main__":main()
