#!/usr/bin/env python3
"""Rebuild a read-only C4 completion/latency-variability audit from preserved reports."""
from __future__ import annotations
import csv, gzip, hashlib, json, re, statistics
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
OUT = Path(__file__).resolve().parent
CAMPAIGN = ROOT / "simulations/campaigns/p1-v2-official-2026-10"
METRICS = ROOT / "simulations/analysis/icit2027_editorial_synthesis_2026-10-27/execution_metrics.csv"
VARIABILITY = ROOT / "simulations/analysis/icit_latency_variability_audit_2026-11-12/per_execution_latency_variability.csv"
LEDGER = CAMPAIGN / "c4_official/results/C4/ledger.jsonl"
CHECKPOINT = CAMPAIGN / "c4_official/results/C4/checkpoint.json"
PAPER = {"C0": "C0", "C1": "C1", "C3": "C2", "C4": "C3"}
FLOW_RE = re.compile(r"\b(F\d{2})\s+RX\b")

def sha(path: Path) -> str:
    h=hashlib.sha256()
    with path.open('rb') as f:
        for b in iter(lambda:f.read(1024*1024),b''): h.update(b)
    return h.hexdigest()

def read_csv(path):
    with path.open(newline='',encoding='utf-8') as f: return list(csv.DictReader(f))

def read_json(path):
    with path.open(encoding='utf-8') as f: return json.load(f)

def sca_latency(path):
    """Stream latency histogram headers; retain only compact summary fields."""
    with gzip.open(path,'rt',encoding='utf-8',errors='replace') as f:
        rec=None
        for line in f:
            if line.startswith('statistic '):
                if rec: yield rec
                m=re.match(r'statistic\s+(.+?)\s+latency:histogram\s*$',line)
                rec={'module':m.group(1),'fields':{},'display':''} if m else None
            elif rec:
                if line.startswith('field '):
                    p=line.rstrip('\n').split(maxsplit=2)
                    if len(p)==3: rec['fields'][p[1]]=p[2]
                elif line.startswith('attr moduledisplaypath '): rec['display']=line.split(' ',2)[2].strip().strip('"')
        if rec: yield rec

def parse_c4_sca(report_path):
    run_root=report_path.parent
    scas=list(run_root.glob('*-#0.sca.gz'))
    if len(scas)!=1: raise RuntimeError(f"{run_root}: expected one compressed SCA, got {len(scas)}")
    std={}; counts={}
    for rec in sca_latency(scas[0]):
        m=FLOW_RE.search(rec['display'])
        if not m: continue
        parts=rec['display'].split('.')
        receiver='.'.join(parts[1:-1]) if len(parts)>2 else ''
        if not receiver: continue
        try:
            std[(m.group(1),receiver)]=float(rec['fields']['stddev'])*1e6
            counts[(m.group(1),receiver)]=int(float(rec['fields']['count']))
        except (KeyError,ValueError): pass
    return std,counts

def parse_tails(report_path):
    paths=list(report_path.parent.glob('**/latency_upper_tails.json.gz'))
    if len(paths)!=1: raise RuntimeError(f"{report_path.parent}: expected one latency_upper_tails.json.gz, got {len(paths)}")
    with gzip.open(paths[0],'rt',encoding='utf-8') as f: d=json.load(f)
    out={}
    for kind in ('packet','image'):
        for key,obj in d.get(kind,{}).items():
            xs=[float(x)*1e6 for x in obj.get('upper_tail_s',[])]
            if xs:
                out[(kind,key)]={'upper_tail_count':len(xs),'upper_tail_q25_us':qtile(xs,.25),
                                  'upper_tail_q75_us':qtile(xs,.75),'upper_tail_iqr_us':qtile(xs,.75)-qtile(xs,.25)}
    return out

def read_flow_deadlines(report_path):
    """Read per-flow deadline values from the preserved receiver summary CSVs."""
    out={}
    for p in report_path.parent.glob('**/*-rx.csv*'):
        opener=gzip.open if p.suffix=='.gz' else open
        with opener(p,'rt',newline='',encoding='utf-8',errors='replace') as f:
            row=next(csv.DictReader(f),None)
        if not row or not row.get('flow') or not row.get('node'): continue
        try: out[(row['flow'],row['node'])]=float(row['deadline_s'])*1e6
        except (TypeError,ValueError): pass
    return out

def acceptance_rows(execution_id, treatment, load, alignment, seed, signature, report, stdmap, tailmap, deadlines, valid=True):
    out=[]
    for flow, fobj in report.get('qos',{}).items():
        for receiver, robj in fobj.get('receivers',{}).items():
            lat=robj.get('latency') or {}
            img=robj.get('image_completion')
            packet_tail=tailmap.get(('packet',f'{flow}/{receiver}'),{})
            image_tail=tailmap.get(('image',f'{flow}/{receiver}'),{})
            out.append({
                'execution_id':execution_id,'article_treatment':treatment,'historical_treatment':{'C0':'C0','C1':'C1','C2':'C3','C3':'C4'}[treatment],
                'load':load,'alignment':alignment,'seed':seed,'calendar_signature':signature,'flow':flow,'receiver':receiver,
                'criticality':fobj.get('criticality'),'deadline_us':(img.get('deadline_s')*1e6 if img and img.get('deadline_s') is not None else deadlines.get((flow,receiver))),
                'offered_packets':robj.get('offered_packets'),'received_packets':robj.get('received_packets'),
                'packet_loss_ratio':robj.get('packet_loss_ratio'),'deadline_miss_ratio_including_losses':robj.get('deadline_miss_ratio_including_loss'),'deadline_misses_received':robj.get('deadline_misses_received'),
                'packet_latency_samples':lat.get('samples'),'packet_p99_us':lat.get('p99_s',None)*1e6 if lat.get('p99_s') is not None else None,
                'packet_max_us':lat.get('max_s',None)*1e6 if lat.get('max_s') is not None else None,
                'packet_latency_stddev_us':stdmap.get((flow,receiver)),
                'packet_upper_tail_count':packet_tail.get('upper_tail_count'),
                'packet_upper_tail_iqr_us':packet_tail.get('upper_tail_iqr_us'),
                'offered_images':img.get('offered_images') if img else None,'completed_images':img.get('completed_images') if img else None,
                'image_deadline_miss_ratio_including_missing':img.get('deadline_miss_ratio_including_missing_images') if img else None,
                'image_p99_us':img.get('p99_s',None)*1e6 if img and img.get('p99_s') is not None else None,
                'image_max_us':img.get('max_s',None)*1e6 if img and img.get('max_s') is not None else None,
                'image_upper_tail_iqr_us':image_tail.get('upper_tail_iqr_us'),
                'run_viable':valid,'run_report':str(report.get('_path',''))})
    return out

def write_csv(path, rows):
    if not rows: return
    with path.open('w',newline='',encoding='utf-8') as f:
        fields=[]
        for row in rows:
            for key in row:
                if key not in fields: fields.append(key)
        w=csv.DictWriter(f,fieldnames=fields,extrasaction='ignore'); w.writeheader(); w.writerows(rows)

def finite(x):
    try: return float(x)==float(x) and abs(float(x))!=float('inf')
    except (TypeError,ValueError): return False
def med(v): return statistics.median(v) if v else None
def diff(a,b): return float(a)-float(b) if finite(a) and finite(b) else None
def qtile(v,p):
    if not v:return None
    x=sorted(v); i=(len(x)-1)*p; lo=int(i); hi=min(lo+1,len(x)-1)
    return x[lo]+(x[hi]-x[lo])*(i-lo)

def main():
    OUT.mkdir(parents=True,exist_ok=True)
    metrics=read_csv(METRICS)
    old_var=read_csv(VARIABILITY)
    variability_by_exec={}
    for r in old_var:
        if r['measure']=='latency' and r['stddev_us'] not in ('','nan','None'):
            variability_by_exec[(r['execution_id'],r['flow'],r['receiver'])]=float(r['stddev_us'])
    ledger=[json.loads(x) for x in LEDGER.read_text().splitlines() if x.strip()]
    checkpoint=read_json(CHECKPOINT)
    if checkpoint.get('status')!='complete' or checkpoint.get('completed')!=180 or len(ledger)!=180:
        raise RuntimeError('C4 is not exactly 180 completed ledger rows; refusing to label final')
    if any(r.get('status')!='completed_valid' or not r.get('technical_valid') for r in ledger):
        raise RuntimeError('C4 ledger includes invalid/incomplete run')
    allrows=[]; c4_count_mismatches=[]
    c4_global=Counter()
    # Reuse previously audited C0/C1/C2 reports and histogram standard deviations.
    for m in metrics:
        if m['treatment'] not in ('C0','C1','C3'): continue
        report_path=ROOT/m['report_path']
        if not report_path.exists() or sha(report_path)!=m['report_sha256']:
            raise RuntimeError(f"Source report hash mismatch: {report_path}")
        report=read_json(report_path); report['_path']=str(report_path.relative_to(ROOT))
        art=PAPER[m['treatment']]
        stdmap={(flow,recv):sd for (eid,flow,recv),sd in variability_by_exec.items() if eid==m['execution_id']}
        tails=parse_tails(report_path); deadlines=read_flow_deadlines(report_path)
        allrows.extend(acceptance_rows(m['execution_id'],art,m['load'],m['alignment'],m['seed'],m['calendar_signature'],report,stdmap,tails,deadlines,report.get('viable',False)))
    # Parse all 180 current C4 scalar files; no simulation or raw-vector expansion.
    for lr in ledger:
        rp=ROOT/lr['run_report']
        if not rp.exists() or sha(rp)!=lr['run_report_sha256']: raise RuntimeError(f"C4 report hash mismatch: {rp}")
        report=read_json(rp); report['_path']=str(rp.relative_to(ROOT))
        c4_global['reported_drops']+=int(report.get('recorded_drops') or 0)
        c4_global['queue_overflow_drops']+=int(report.get('queue_overflow_drop_total_post_warmup_including_drain') or 0)
        c4_global['pending_at_end']+=int(report.get('pending_packet_count_at_simulation_end') or 0)
        c4_global['application_viable']+=int(bool(lr.get('application_viable')))
        c4_global['stability_viable']+=int(bool(lr.get('stability_viable')))
        c4_global['sampled_sync_viable']+=int(bool(lr.get('sampled_sync_viable')))
        c4_global['continuous_sync_not_verified']+=int(lr.get('continuous_sync_status')=='not_verified')
        stdmap,scacounts=parse_c4_sca(rp)
        if not stdmap: raise RuntimeError(f"No latency histogram stddevs found for {lr['execution_id']}")
        for flow,fobj in report.get('qos',{}).items():
            for receiver,robj in fobj.get('receivers',{}).items():
                expected=(robj.get('latency') or {}).get('samples')
                observed=scacounts.get((flow,receiver))
                if expected is not None and observed!=int(expected):
                    c4_count_mismatches.append({'execution_id':lr['execution_id'],'flow':flow,'receiver':receiver,'report_samples':expected,'sca_samples':observed})
        tails=parse_tails(rp)
        deadlines=read_flow_deadlines(rp)
        allrows.extend(acceptance_rows(lr['execution_id'],'C3',lr['load'],lr['alignment'],lr['seed'],lr['calendar_signature'],report,stdmap,tails,deadlines,lr['result_viable']))
    runs={r['execution_id']:r for r in allrows}
    run_counts=Counter(r['article_treatment'] for r in runs.values())
    if run_counts.get('C3')!=180: raise RuntimeError(f"Unexpected editorial C3 run count: {run_counts}")
    # Check C2/C3 calendar pairing using signed calendar identity, not seed equality.
    sig_bad=[]
    for lr in ledger:
        for historical in ('C0','C1','C3'):
            eid=lr['execution_id'].replace('C4_',historical+'_',1)
            found=next((r for r in metrics if r['execution_id']==eid and r['treatment']==historical),None)
            if found is None or found['calendar_signature']!=lr['calendar_signature']:
                sig_bad.append((historical,eid))
    if sig_bad: raise RuntimeError(f"Paired C4 calendar signature mismatch/missing versus C0/C1/C2: {len(sig_bad)}")
    if c4_count_mismatches: raise RuntimeError(f"C4 SCA/report sample-count mismatches: {len(c4_count_mismatches)}")
    c2_hist_bad=[r for r in old_var if r['paper_treatment']=='C2' and r['measure']=='latency' and r['histogram_count_matches_rx_csv']!='True']
    if c2_hist_bad: raise RuntimeError(f"C2 latency histogram/RX count mismatches: {len(c2_hist_bad)}")
    write_csv(OUT/'per_execution_flow_metrics.csv',allrows)
    # Pair metrics within cell/seed/flow; runs remain the statistical unit.
    bykey={(r['article_treatment'],r['load'],r['alignment'],str(r['seed']),r['flow'],r['receiver']):r for r in allrows}
    pairs=[]
    for (tr,load,align,seed,flow,recv),a in list(bykey.items()):
        if tr!='C3': continue
        c2=bykey.get(('C2',load,align,seed,flow,recv))
        if not c2: continue
        pairs.append({'load':load,'alignment':align,'seed':seed,'flow':flow,'receiver':recv,
          'calendar_paired':c2['calendar_signature']==a['calendar_signature'],
          'C2_viable':c2['run_viable'],'C3_viable':a['run_viable'],
          'C2_packet_p99_us':c2['packet_p99_us'],'C3_packet_p99_us':a['packet_p99_us'],
          'C3_minus_C2_packet_p99_us':diff(a['packet_p99_us'],c2['packet_p99_us']),
          'C2_packet_max_us':c2['packet_max_us'],'C3_packet_max_us':a['packet_max_us'],
          'C3_minus_C2_packet_max_us':diff(a['packet_max_us'],c2['packet_max_us']),
          'C2_latency_sd_us':c2['packet_latency_stddev_us'],'C3_latency_sd_us':a['packet_latency_stddev_us'],
          'C3_minus_C2_latency_sd_us':diff(a['packet_latency_stddev_us'],c2['packet_latency_stddev_us']),
          'C2_upper_tail_iqr_us':c2['packet_upper_tail_iqr_us'],'C3_upper_tail_iqr_us':a['packet_upper_tail_iqr_us'],
          'C3_minus_C2_upper_tail_iqr_us':diff(a['packet_upper_tail_iqr_us'],c2['packet_upper_tail_iqr_us']),
          'C2_deadline_miss_ratio':c2['deadline_miss_ratio_including_losses'],'C3_deadline_miss_ratio':a['deadline_miss_ratio_including_losses'],
          'C2_offered':c2['offered_packets'],'C2_received':c2['received_packets'],'C3_offered':a['offered_packets'],'C3_received':a['received_packets']})
    write_csv(OUT/'paired_C3_vs_C2_by_flow.csv',pairs)
    summary=[]
    flows=sorted({r['flow'] for r in allrows})
    for tr in ('C0','C1','C2','C3'):
      for load in ('L0','L1','L2'):
       for align in ('A0','A1'):
        for flow in flows:
         grp=[r for r in allrows if r['article_treatment']==tr and r['load']==load and r['alignment']==align and r['flow']==flow]
         if not grp: continue
         vals=lambda k:[float(r[k]) for r in grp if r.get(k) not in ('',None) and finite(r[k])]
         summary.append({'article_treatment':tr,'load':load,'alignment':align,'flow':flow,'receiver':grp[0]['receiver'],
           'n_runs':len({r['execution_id'] for r in grp}),'n_latency_sd':len(vals('packet_latency_stddev_us')),
           'median_packet_p99_us':med(vals('packet_p99_us')),'median_packet_max_us':med(vals('packet_max_us')),
           'median_within_run_latency_sd_us':med(vals('packet_latency_stddev_us')),
           'median_deadline_miss_ratio_per_run':med(vals('deadline_miss_ratio_including_losses')),
           'runs_with_misses':sum(float(r['deadline_miss_ratio_including_losses'] or 0)>0 for r in grp),
           'runs_with_packet_loss':sum(float(r['received_packets'] or 0)<float(r['offered_packets'] or 0) for r in grp),
           'median_offered_packets':med(vals('offered_packets')),'median_received_packets':med(vals('received_packets'))})
    write_csv(OUT/'cell_flow_summary.csv',summary)
    # For groups, first take the worst flow-level statistic inside each run;
    # summarize those per-run values, preserving the execution as the unit.
    family_defs={'radars':{'F06','F07'},'brakes':{'F08','F09','F10'}}
    fmets=['packet_p99_us','packet_max_us','packet_latency_stddev_us','packet_upper_tail_iqr_us']
    famrun={}
    for fam,ids in family_defs.items():
      for r in allrows:
       if r['flow'] not in ids: continue
       key=(r['article_treatment'],r['load'],r['alignment'],str(r['seed']),fam)
       for metric in fmets:
        v=r.get(metric)
        if finite(v): famrun.setdefault(key,{}).setdefault(metric,[]).append(float(v))
    famrows=[]
    for (tr,load,align,seed,fam),md in sorted(famrun.items()):
      row={'article_treatment':tr,'load':load,'alignment':align,'seed':seed,'flow_group':fam}
      for metric in fmets: row['max_'+metric]=max(md.get(metric,[])) if md.get(metric) else None
      famrows.append(row)
    write_csv(OUT/'critical_group_per_run.csv',famrows)
    famsum=[]
    for tr in ('C0','C1','C2','C3'):
     for load in ('L0','L1','L2'):
      for align in ('A0','A1'):
       for fam in family_defs:
        gg=[r for r in famrows if r['article_treatment']==tr and r['load']==load and r['alignment']==align and r['flow_group']==fam]
        if not gg: continue
        row={'article_treatment':tr,'load':load,'alignment':align,'flow_group':fam,'n_runs':len(gg)}
        for metric in fmets:
         vs=[float(r['max_'+metric]) for r in gg if finite(r.get('max_'+metric))]
         row['median_run_max_'+metric]=med(vs); row['q1_run_max_'+metric]=qtile(vs,.25); row['q3_run_max_'+metric]=qtile(vs,.75)
        famsum.append(row)
    write_csv(OUT/'critical_group_summary.csv',famsum)
    fpair=[]
    fmap={(r['article_treatment'],r['load'],r['alignment'],r['seed'],r['flow_group']):r for r in famrows}
    for (tr,load,align,seed,fam),c3 in list(fmap.items()):
      if tr!='C3': continue
      for base in ('C0','C1','C2'):
       other=fmap.get((base,load,align,seed,fam))
       if not other: continue
       row={'load':load,'alignment':align,'seed':seed,'flow_group':fam,'baseline_treatment':base,'C3_treatment':'C3'}
       for metric in fmets:
        a=other.get('max_'+metric); b=c3.get('max_'+metric)
        row[base+'_max_'+metric]=a; row['C3_max_'+metric]=b
        row['C3_minus_'+base+'_max_'+metric]=diff(b,a)
       fpair.append(row)
    write_csv(OUT/'paired_critical_group_deltas.csv',fpair)
    overall_group={}
    for fam in family_defs:
      overall_group[fam]={}
      for tr in ('C0','C1','C2','C3'):
       overall_group[fam][tr]={}
       for metric in fmets:
        vv=[float(r['max_'+metric]) for r in famrows if r['article_treatment']==tr and r['flow_group']==fam and finite(r.get('max_'+metric))]
        overall_group[fam][tr][metric]={'n_runs':len(vv),'median_run_max':med(vv),'q1':qtile(vv,.25),'q3':qtile(vv,.75)}
    paired_group_overall={}
    for fam in family_defs:
      paired_group_overall[fam]={}
      for base in ('C0','C1','C2'):
       paired_group_overall[fam][base]={}
       for metric in fmets:
        key='C3_minus_'+base+'_max_'+metric
        ds=[float(r[key]) for r in fpair if r['flow_group']==fam and r['baseline_treatment']==base and finite(r.get(key))]
        paired_group_overall[fam][base][metric]={'n_pairs':len(ds),'median_delta':med(ds),
          'C3_lower':sum(x<0 for x in ds),'equal':sum(x==0 for x in ds),'C3_higher':sum(x>0 for x in ds)}
    c4_rows=[r for r in allrows if r['article_treatment']=='C3']
    c4_flow_max={}
    for fid in ('F01','F02','F03','F04','F05','F06','F07','F08','F09','F10'):
      gg=[r for r in c4_rows if r['flow']==fid]
      if not gg: continue
      c4_flow_max[fid]={
        'runs':len({r['execution_id'] for r in gg}),
        'max_packet_p99_us':max((float(r['packet_p99_us']) for r in gg if finite(r.get('packet_p99_us'))),default=None),
        'max_packet_observed_us':max((float(r['packet_max_us']) for r in gg if finite(r.get('packet_max_us'))),default=None),
        'max_image_p99_us':max((float(r['image_p99_us']) for r in gg if finite(r.get('image_p99_us'))),default=None),
        'max_image_observed_us':max((float(r['image_max_us']) for r in gg if finite(r.get('image_max_us'))),default=None),
        'offered_packets':sum(int(r['offered_packets'] or 0) for r in gg),
        'received_packets':sum(int(r['received_packets'] or 0) for r in gg),
        'offered_images':sum(int(r['offered_images'] or 0) for r in gg),
        'completed_images':sum(int(r['completed_images'] or 0) for r in gg)}
    gates=[]
    for tr in ('C0','C1','C2','C3'):
      for load in ('L0','L1','L2'):
       for align in ('A0','A1'):
        rr=[r for r in runs.values() if r['article_treatment']==tr and r['load']==load and r['alignment']==align]
        gates.append({'article_treatment':tr,'load':load,'alignment':align,'included_runs':len(rr),
          'runs_viable':sum(bool(r['run_viable']) for r in rr),'runs_rejected':sum(not bool(r['run_viable']) for r in rr)})
    write_csv(OUT/'cell_acceptance.csv',gates)
    cells=Counter((r['load'],r['alignment']) for r in ledger)
    summary_json={'cutoff': '2026-12-09 09:13:00 -03:00', 'snapshot_id':checkpoint.get('snapshot_id'),
      'article_treatment_coverage':{},
      'C4':{'runs':len(ledger),'viable':sum(bool(r['result_viable']) for r in ledger),'by_cell':{f'{a}/{b}':n for (a,b),n in sorted(cells.items())},**dict(c4_global),'critical_flow_extrema':c4_flow_max},
      'critical_group_max_of_flow_statistics_summarized_across_runs':overall_group,
      'paired_C3_minus_baseline_group_deltas':paired_group_overall,
      'interpretation_limits':['C2/C3 compare complete policies, not isolated TAS.', 'Latency SD and upper-tail IQR are orderless distribution-spread measures, not packet-to-packet IPDV.', 'Sampled synchronization passed; continuous compliance not verified.', 'C4 remains marked official_c4_validated=false.']}
    for tr in ('C0','C1','C2','C3'):
      trows=[r for r in runs.values() if r['article_treatment']==tr]
      summary_json['article_treatment_coverage'][tr]={'runs':len(trows),'viable':sum(bool(r['run_viable']) for r in trows)}
    (OUT/'summary.json').write_text(json.dumps(summary_json,indent=2)+'\n')
    pair_summary=[]
    for load in ('L0','L1','L2'):
     for align in ('A0','A1'):
      for flow in sorted({p['flow'] for p in pairs}):
       g=[p for p in pairs if p['load']==load and p['alignment']==align and p['flow']==flow and p['calendar_paired']]
       if not g: continue
       for metric,col in [('p99','C3_minus_C2_packet_p99_us'),('max','C3_minus_C2_packet_max_us'),('latency_sd','C3_minus_C2_latency_sd_us'),('upper_tail_iqr','C3_minus_C2_upper_tail_iqr_us')]:
        ds=[float(p[col]) for p in g if p[col] not in (None,'') and finite(p[col])]
        pair_summary.append({'load':load,'alignment':align,'flow':flow,'metric':metric,'n_paired_runs':len(ds),
          'median_C3_minus_C2':med(ds),'q1_delta':qtile(ds,.25),'q3_delta':qtile(ds,.75),
          'C3_lower_count':sum(d<0 for d in ds),'equal_count':sum(d==0 for d in ds),'C3_higher_count':sum(d>0 for d in ds)})
    write_csv(OUT/'paired_delta_summary.csv',pair_summary)
    cells=Counter((r['load'],r['alignment']) for r in ledger)
    manifest={'cutoff_local':'2026-12-09 09:13:00 -03:00; C4 checkpoint snapshot c4-d3-fee029e1ee116b48',
      'C4_checkpoint':str(CHECKPOINT.relative_to(ROOT)),'C4_checkpoint_sha256':sha(CHECKPOINT),
      'C4_ledger':str(LEDGER.relative_to(ROOT)),'C4_ledger_sha256':sha(LEDGER),'C4_completed_valid':len(ledger),
      'C4_viable':sum(bool(r['result_viable']) for r in ledger),'C4_cells':{f'{a}/{b}':n for (a,b),n in sorted(cells.items())},
      'C4_l3':'rejected in service admissibility triage; no C4 L3 simulation',
      'article_to_historical':{'C0':'C0','C1':'C1','C2':'C3 (calibrated CBS)','C3':'C4 (joint CBS/TAS)'},
      'comparison_scope':'C2 versus C3 compares complete policies, not isolated TAS effect.',
      'pairing':'All 180 C4 calendar signatures match the corresponding C0, C1, and historical C3 (article C2) signatures.',
          'variability_metric':'Within-run standard deviation of per-packet end-to-end latency from INET scalar histograms and IQR of retained slowest 1% per-run latency samples. Both describe latency-distribution spread; packet sequence order was not retained, so neither is successive-packet IPDV/jitter.',
      'sync':'Sampled synchronization recorded; continuous compliance not verified.',
      'sources':{str(METRICS.relative_to(ROOT)):sha(METRICS),str(VARIABILITY.relative_to(ROOT)):sha(VARIABILITY),str(LEDGER.relative_to(ROOT)):sha(LEDGER),str(CHECKPOINT.relative_to(ROOT)):sha(CHECKPOINT)},
      'calendar_signature_mismatches':len(sig_bad),'C2_histogram_count_mismatches':len(c2_hist_bad),'C4_SCA_report_sample_count_mismatches':len(c4_count_mismatches),
      'outputs':{p.name:sha(p) for p in OUT.glob('*.csv')} | {'summary.json':sha(OUT/'summary.json')},
      'analysis_script_sha256':sha(Path(__file__).resolve())}
    (OUT/'analysis_manifest.json').write_text(json.dumps(manifest,indent=2)+'\n')
    print(json.dumps({'C4_runs':len(ledger),'C4_viable':manifest['C4_viable'],'C4_cells':manifest['C4_cells'],
      'paired_flow_rows':len(pairs),'calendar_mismatches':len(sig_bad),'C2_histogram_mismatches':len(c2_hist_bad),'outputs':manifest['outputs']},indent=2))

if __name__=='__main__': main()
