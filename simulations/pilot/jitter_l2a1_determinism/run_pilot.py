#!/usr/bin/env python3
"""Sequential, checkpointed short L2/A1 IPDV pilot; no campaign files modified."""
from __future__ import annotations

import argparse
import csv
import fcntl
import gzip
import hashlib
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
SIM = ROOT / "simulations"
HERE = Path(__file__).resolve().parent
OLD = ROOT / "simulations/pilot/jitter_ipdv_screen"
OUT = HERE / "results"
SEEDS = (1001, 1002, 1003)
LOAD, ALIGNMENT = "L2", "A1"
WARMUP_S, MEASURE_S, DRAIN_S = 1.0, 10.0, 0.05
STOP_S = WARMUP_S + MEASURE_S + DRAIN_S
TREATMENTS = (
    ("SP_sync", "IPDV_SP_sync", "C0"),
    ("Preshaping_sync", "IPDV_Preshaping_sync", "C1"),
    ("CBS_reduction11_sync", "IPDV_CBS_reduction11_sync", "C2_calibrated_reduction11"),
    ("D3_noTAS", "IPDV_D3_noTAS", "C4_D3_absolute_CBS_open_gates"),
    ("D3_TAS", "IPDV_D3_TAS", "C4_D3_absolute_CBS_TAS"),
)
FLOWS = (2, 5, 6, 7, 8, 9, 10)
RECEIVERS = {
    2: "HPC.app[1]", 5: "HPC.app[4]", 6: "HPC.app[5]", 7: "HPC.app[6]",
    8: "BRAKE1.app[0]", 9: "BRAKE2.app[0]", 10: "BRAKE3.app[0]",
}
MEM_PRE_GIB, MEM_RUN_GIB = 9.0, 7.5
DISK_PRE_GIB, DISK_RUN_GIB = 45.0, 40.0
EXPECTED = len(SEEDS) * len(TREATMENTS)
LOCK_PATH = OUT / ".pilot.lock"
PROGRESS_RE = re.compile(r"^\*\* Event #\d+\s+t=([0-9.eE+-]+).*?(\d{1,3})% completed", re.M)


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def atomic_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with tmp.open("w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, sort_keys=True); f.write("\n"); f.flush(); os.fsync(f.fileno())
    tmp.replace(path)


def mem_gib() -> float:
    try:
        for line in Path("/proc/meminfo").read_text().splitlines():
            if line.startswith("MemAvailable:"):
                return int(line.split()[1]) / 1024**2
    except OSError:
        pass
    return 0.0


def disk_gib() -> float:
    return shutil.disk_usage(ROOT).free / 1024**3


def process_table() -> list[tuple[int, str]]:
    matches = []
    for proc in Path("/proc").iterdir() if Path("/proc").is_dir() else []:
        if not proc.name.isdigit():
            continue
        try:
            comm = (proc / "comm").read_text().strip()
            argv = [x.decode(errors="replace") for x in (proc / "cmdline").read_bytes().split(b"\0") if x]
        except OSError:
            continue
        if comm in {"zonal-ivn-tsn", "opp_run", "opp_run_dbg"} or any(
            Path(x).name in {"run_campaign.py", "run_c4_campaign.py", "run_c4_priority_campaign.py", "run_official_campaign.py"}
            for x in argv
        ):
            matches.append((int(proc.name), " ".join(argv)))
    return matches


def require(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


def load_profile() -> dict[str, int]:
    path = ROOT / "simulations/campaigns/p1-v2-official-2026-10/results/calibration/C3_calibration.json"
    data = json.loads(path.read_text())
    require(data.get("status") == "frozen_and_accepted" and data.get("final_profile_id") == "reduction_11",
            "accepted reduction_11 calibration record is missing or changed")
    profile = {str(k): int(v) for k, v in data.get("selected_profile_bps", {}).items()}
    require(len(profile) == 24 and all(v > 0 for v in profile.values()),
            f"expected 24 positive reduction_11 L2 reservations, got {len(profile)}")
    frozen = json.loads((HERE / "reduction11_profile_bps.json").read_text())
    require(profile == {str(k): int(v) for k, v in frozen.items()},
            "local reduction_11 table differs from the accepted calibration JSON")
    return profile


def d3_profile() -> dict[str, int]:
    path=ROOT/"simulations/c4_official/C4_D3_absolute_profile.ini"
    values={}
    for line in path.read_text().splitlines():
        m=re.match(r'^\*\.(.+\.eth\[\d+\])\.macLayer\.queue\.transmissionSelectionAlgorithm\[(\d+)\]\.idleSlope\s*=\s*(\d+)bps$',line.strip())
        if m:values[f"{m.group(1)}/TC{m.group(2)}"]=int(m.group(3))
    require(len(values)==24,"expected the frozen 24-entry D3 profile")
    return values


def runtime_paths() -> tuple[Path, Path, Path]:
    manifest_path = HERE / "runtime/runtime_manifest.json"
    require(manifest_path.is_file(), "pilot-local isolated runtime manifest is missing")
    manifest = json.loads(manifest_path.read_text())
    binary, plugin = HERE / manifest["isolated_binary"], HERE / manifest["isolated_plugin"]
    require(binary.is_file() and sha256(binary) == manifest["isolated_binary_sha256"], "instrumented binary hash mismatch")
    require(plugin.is_file() and sha256(plugin) == manifest["isolated_plugin_sha256"], "C4 probe plugin hash mismatch")
    source_manifest = json.loads((OLD / "runtime_manifest.json").read_text())
    src = OLD / "runtime/src/applications/CatalogUdpApp.ned"
    require(sha256(src) == source_manifest["instrumented_source_sha256"]["runtime/src/applications/CatalogUdpApp.ned"],
            "pinned CatalogUdpApp NED definition changed")
    ned = src.read_text()
    require("packetSequenceForJitter" in ned and "latency" in ned, "runtime lacks paired latency/sequence recording")
    return binary, plugin, manifest_path


def omnet_version(binary: Path, inet: Path, omnet: Path) -> str:
    env=os.environ.copy()
    env["LD_LIBRARY_PATH"]=":".join(x for x in (str(inet/"src"),str(omnet/"lib"),env.get("LD_LIBRARY_PATH","")) if x)
    proc=subprocess.run([str(binary),"-v"],cwd=SIM,env=env,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True,timeout=20)
    require(proc.returncode==0,f"could not query OMNeT++ binary version: {proc.stdout[-500:]}")
    match=re.search(r"Version:\s*([^\n]+)",proc.stdout)
    return match.group(1).strip() if match else proc.stdout.splitlines()[1].strip()


def check_environment() -> tuple[Path, Path]:
    manifest = json.loads((OLD / "runtime_manifest.json").read_text())
    inet = Path(os.environ.get("INET_ROOT", manifest["inet_root"])).resolve()
    require((inet / "src").is_dir(), f"INET_ROOT/src not found: {inet}/src")
    omnet = Path(os.environ.get("OMNETPP_ROOT", inet.parents[1])).resolve()
    return inet, omnet


def ned_search_dirs(inet: Path) -> list[Path]:
    """Return the same absolute NED roots for preflight, config queries, and runs."""
    # NED definitions are taken from the preserved source runtime. Its copied .ned
    # tree is the canonical package root; the pilot-local runtime contains only C++.
    return [OLD / "runtime/src", SIM, SIM / "c4_official", ROOT / "tests", inet / "src"]


def checked_ned_path(inet: Path) -> str:
    paths = ned_search_dirs(inet)
    missing = [str(path) for path in paths if not path.is_dir()]
    require(not missing, f"NED search path contains missing directories: {missing}")
    return ":".join(str(path.resolve()) for path in paths)


def validate_ned_sources(inet: Path, omnet: Path) -> dict:
    """Run OMNeT++'s NED syntax/package validator without initializing a network."""
    tool = omnet / "bin/opp_nedtool"
    require(tool.is_file(), f"OMNeT++ NED validator not found: {tool}")
    paths = ned_search_dirs(inet)
    checked_ned_path(inet)
    env = os.environ.copy()
    env["LD_LIBRARY_PATH"] = ":".join(
        x for x in (str(inet / "src"), str(omnet / "lib"), env.get("LD_LIBRARY_PATH", "")) if x
    )
    proc = subprocess.run([str(tool), "validate", *map(str, paths)], cwd=SIM, env=env,
                          stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=60)
    require(proc.returncode == 0, f"NED source validation failed: {proc.stdout[-3000:]}")
    return {"status": "pass", "validator": str(tool), "directories": [str(p.resolve()) for p in paths]}


def query_omnet_configs(binary: Path, plugin: Path, inet: Path) -> list[str]:
    """Parse each selected INI configuration via OMNeT++'s query-only path; starts no simulation."""
    ned=checked_ned_path(inet)
    common=[str(binary),"-u","Cmdenv","-n",ned,"-f","omnetpp.ini",
        "-f","c4_official/C4_D3_absolute_profile.ini",
        "-f","campaigns/p1-v2-official-2026-10/c4_official/c4_official.ini",
        "-f",str((HERE/"l2a1_ipdv.ini").relative_to(SIM)),"-l",str(plugin),
        "--network=zonal_ivn_tsn.simulations.c4_official.C4Instrumented"]
    # Match the already-tested fixed-profile pilot runner. The clock submodule
    # is conditional in INET, so pin these flags before network construction.
    common.extend(("--*.HPC.hasTimeSynchronization=true",
                   "--*.CSW.hasTimeSynchronization=true",
                   "--*.Z*.ZSW.hasTimeSynchronization=true"))
    omnet=Path(os.environ.get("OMNETPP_ROOT",inet.parents[1])).resolve()
    env=os.environ.copy()
    env["LD_LIBRARY_PATH"]=":".join(x for x in (str(inet/"src"),str(omnet/"lib"),env.get("LD_LIBRARY_PATH","")) if x)
    checked=[]
    for name,config,_ in TREATMENTS:
        proc=subprocess.run(common+["-c",config,"-q","numruns"],cwd=SIM,env=env,
            stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True,timeout=30)
        require(proc.returncode==0 and f"Config: {config}" in proc.stdout and "Number of runs: 1" in proc.stdout,
            f"OMNeT++ query-only configuration parse failed for {config}: {proc.stdout[-1200:]}")
        # runconfig exposes inherited assignments. OMNeT++ uses the first
        # matching assignment; make sure the guarded IPDV mapping wins over
        # catalog-bindings.ini's legacy udp.destPort-only expression.
        detail=subprocess.run(common+["-c",config,"-q","runconfig"],cwd=SIM,env=env,
            stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True,timeout=30)
        require(detail.returncode==0,
            f"OMNeT++ resolved-config query failed for {config}: {detail.stdout[-1200:]}")
        mapping_lines=[line.strip() for line in detail.stdout.splitlines()
            if line.strip().startswith("*.HPC.bridging.streamIdentifier.identifier.mapping =")]
        require(mapping_lines and "has(udp)" in mapping_lines[0] and "expr(udp.destPort" not in mapping_lines[0],
            f"unsafe effective HPC stream mapping for {config}; expected guarded has(udp) mapping first, got: "
            f"{mapping_lines[:2]}")
        checked.append(config)
    return checked


def verify_inputs() -> tuple[dict, Path, Path, Path, Path]:
    profile = load_profile()
    binary, plugin, runtime_manifest = runtime_paths()
    inet, omnet = check_environment()
    ini = HERE / "l2a1_ipdv.ini"
    require(ini.is_file(), "local L2/A1 overlay missing")
    text = ini.read_text()
    for name, _, _ in TREATMENTS:
        require(f"[Config IPDV_{name}]" in text, f"missing configuration IPDV_{name}")
    for key, value in profile.items():
        egress, tc_text = key.rsplit("/TC", 1)
        host, port_part = egress.split(".eth[", 1)
        port_index = port_part.rstrip("]")
        needle = f"*.{host}.eth[{port_index}].macLayer.queue.transmissionSelectionAlgorithm[{tc_text}].idleSlope = {value}bps"
        require(needle in text, f"reduction_11 overlay mismatch/missing: {key}={value}")
    require(set(d3_profile())==set(profile),"D3 absolute profile does not contain the same 24 egress/TC instances as reduction_11")
    matrix = SIM / "campaigns/p1-v2-official-2026-10/c4_official/matrix.csv"
    require(matrix.is_file(), "official transient calendar matrix missing")
    return profile, binary, plugin, inet, omnet


def preflight(*, runtime: bool = False, allow_pid: int | None = None) -> dict:
    if runtime:
        inet, omnet = check_environment()
        binary = plugin = None
    else:
        profile, binary, plugin, inet, omnet = verify_inputs()
    conflicts = [(pid, cmd) for pid, cmd in process_table() if pid != allow_pid]
    require(not conflicts, "active simulator/campaign process found; pilot will not start concurrently: " +
            "; ".join(f"PID {pid} {cmd[:120]}" for pid, cmd in conflicts))
    mem, disk = mem_gib(), disk_gib()
    min_mem = MEM_RUN_GIB if runtime else MEM_PRE_GIB
    min_disk = DISK_RUN_GIB if runtime else DISK_PRE_GIB
    require(mem >= min_mem, f"MemAvailable {mem:.2f} GiB; requires at least {min_mem:.1f} GiB")
    require(disk >= min_disk, f"free disk {disk:.2f} GiB; requires at least {min_disk:.1f} GiB")
    ned_validation=validate_ned_sources(inet,omnet) if not runtime else {"status":"checked_at_initial_preflight"}
    config_queries=query_omnet_configs(binary,plugin,inet) if not runtime else []
    return {"status": "preflight_pass", "simulation_started": False, "jobs": 1,
            "MemAvailable_GiB": round(mem, 2), "free_disk_GiB": round(disk, 2),
            "binary_sha256": sha256(binary) if binary else "verified_at_initial_preflight",
            "plugin_sha256": sha256(plugin) if plugin else "verified_at_initial_preflight",
            "profile_entries": len(profile) if not runtime else None,
            "NED_search_directories": [str(path.resolve()) for path in ned_search_dirs(inet)],
            "NED_search_directories_exist": all(path.is_dir() for path in ned_search_dirs(inet)),
            "NED_source_validation": ned_validation,
            "OMNeT_query_only_configs": config_queries,
            "OMNeT++_version": omnet_version(binary,inet,omnet) if not runtime else "verified_at_initial_preflight",
            "INET_ROOT": str(inet), "OMNETPP_ROOT": str(omnet)}


def calendar_copies() -> dict:
    source_matrix = SIM / "campaigns/p1-v2-official-2026-10/c4_official/matrix.csv"
    with source_matrix.open(newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    out = OUT / "calendars"; out.mkdir(parents=True, exist_ok=True)
    result = {}
    for seed in SEEDS:
        row = next((x for x in rows if x["load"] == LOAD and x["alignment"] == ALIGNMENT and int(x["seed"]) == seed), None)
        require(row is not None, f"calendar index missing for {LOAD}/{ALIGNMENT}/seed{seed}")
        src = SIM / row["calendar_file"]
        require(src.is_file() and sha256(src) == row["calendar_file_sha256"], f"official calendar hash mismatch: {src}")
        with src.open(newline="", encoding="utf-8") as f:
            events = [x for x in csv.DictReader(f) if int(x["block"]) < int(MEASURE_S)]
        require(len(events) == int(MEASURE_S) * 2, f"expected 2 transient events per measured second for seed {seed}; got {len(events)}")
        target = out / f"L2_A1_seed{seed}_first10s.csv"
        fields = ["flow", "block", "signature", "start", "duration", "volume_bytes", "volume_layer"]
        with target.open("w", newline="", encoding="utf-8") as f:
            # TrafficPlan reads the header with std::getline and compares it literally;
            # CRLF leaves a trailing '\r' and is rejected by that parser.
            writer = csv.DictWriter(f, fieldnames=fields, lineterminator="\n")
            writer.writeheader(); writer.writerows(events)
        with target.open("rb") as f:
            require(f.readline() == b"flow,block,signature,start,duration,volume_bytes,volume_layer\n",
                    f"calendar header/line-ending mismatch: {target}")
        result[str(seed)] = {"source": str(src.relative_to(ROOT)), "source_sha256": sha256(src),
                             "source_signature": row["calendar_signature"], "source_event_count": len(events),
                             "copy": str(target.relative_to(ROOT)), "copy_sha256": sha256(target)}
    atomic_json(OUT / "calendar_manifest.json", result)
    return result


def drift(seed: int, node: str) -> float:
    value = int.from_bytes(hashlib.sha256(
        f"p1-v2-official-2026-10:C4:ConstantDriftOscillator:{seed}:{node}".encode()).digest()[:8], "big")
    return -50.0 + 100.0 * value / (2**64 - 1)


def ledger() -> dict[str, dict]:
    path = OUT / "ledger.jsonl"; rows = {}
    if path.is_file():
        for line in path.read_text().splitlines():
            if line.strip():
                row = json.loads(line); rows[row["execution_id"]] = row
    return rows


def update_status(status: str, active: dict | None = None, message: str = "") -> None:
    rows = ledger()
    atomic_json(OUT / "pilot_status.json", {
        "pilot": "jitter_l2a1_determinism", "status": status, "message": message,
        "expected_runs": EXPECTED, "completed_runs": len(rows), "active": active,
        "completed_ids": sorted(rows), "loads": [LOAD], "alignments": [ALIGNMENT],
        "seeds": list(SEEDS), "treatments": [x[0] for x in TREATMENTS],
        "updated_local": time.strftime("%Y-%m-%d %H:%M:%S"),
        "MemAvailable_GiB": round(mem_gib(), 2), "free_disk_GiB": round(disk_gib(), 2)})


def append_ledger(row: dict) -> None:
    with (OUT / "ledger.jsonl").open("a", encoding="utf-8") as f:
        f.write(json.dumps(row, sort_keys=True) + "\n"); f.flush(); os.fsync(f.fileno())


def sha_uncompressed_gz(path: Path) -> str:
    h = hashlib.sha256()
    with gzip.open(path, "rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def compress_verified(path: Path) -> None:
    if not path.is_file() or path.suffix == ".gz":
        return
    digest = sha256(path); tmp = path.with_suffix(path.suffix + ".gz.tmp")
    with path.open("rb") as src, gzip.open(tmp, "wb", compresslevel=5) as dst:
        shutil.copyfileobj(src, dst, 1024 * 1024)
    require(sha_uncompressed_gz(tmp) == digest, f"lossless compression verification failed: {path}")
    tmp.replace(path.with_suffix(path.suffix + ".gz")); path.unlink()


def sim_command(treatment: str, configname: str, seed: int, dest: Path, calendar: Path,
                binary: Path, plugin: Path, inet: Path) -> list[str]:
    rel = dest.relative_to(SIM).as_posix()
    cal_rel = calendar.relative_to(SIM).as_posix()
    cmd = [str(binary), "-u", "Cmdenv", "-n",
           checked_ned_path(inet),
           "-f", "omnetpp.ini", "-f", "c4_official/C4_D3_absolute_profile.ini",
           "-f", "campaigns/p1-v2-official-2026-10/c4_official/c4_official.ini",
           "-f", str((HERE/"l2a1_ipdv.ini").relative_to(SIM)),
           "-c", configname, "-l", str(plugin), "--cmdenv-express-mode=true", "--cmdenv-event-banners=false",
           "--network=zonal_ivn_tsn.simulations.c4_official.C4Instrumented",
           f"--seed-set={seed}", f"--result-dir={rel}", f"--sim-time-limit={STOP_S:.2f}s",
           f"--warmup-period={WARMUP_S:g}s", f"--*.trafficPlan.warmup={WARMUP_S:g}s",
           f"--*.trafficPlan.measurement={MEASURE_S:g}s", "--*.trafficPlan.traceReleases=true",
           f'--*.trafficPlan.transientCalendarFile="{cal_rel}"',
           f'--*.realClockTrace.outputFile="{(dest/"packet_events.csv").resolve()}"',
           f'--*.clockPrecision.outputFile="{(dest/"clock_precision.csv").resolve()}"',
           f"--*.clockPrecision.stopAt={STOP_S:.2f}s", "--*.clockPrecision.sampleInterval=1ms",
           "--*.realClockTrace.packetTraceStride=256", "--*.realClockTrace.gateTraceUntil=1ms",
           "--*.realClockTrace.traceQueueStates=false", "--*.realClockTrace.traceCreditStates=false",
           "--**.transmissionGate[*].gateState.result-recording-modes=+vector",
           "--**.transmissionGate[*].guardBandState.result-recording-modes=+vector"]
    # Same explicit clock-instantiation overrides used by the corrected C4
    # runner; INI declarations remain for human-readable configuration.
    cmd.extend(("--*.HPC.hasTimeSynchronization=true",
                "--*.CSW.hasTimeSynchronization=true",
                "--*.Z*.ZSW.hasTimeSynchronization=true"))
    # Same physical oscillator realization across all arms for a given seed.
    for node in ("HPC", "CSW", "Z1.ZSW", "Z2.ZSW", "Z3.ZSW"):
        cmd.append(f"--*.{node}.clock.oscillator.driftRate={drift(seed,node):.12f}ppm")
    if treatment in {"D3_noTAS", "D3_TAS", "CBS_reduction11_sync"}:
        cmd.append("--**.numCredits.result-recording-modes=vector,max,min,timeavg")
    return cmd


def validate_vectors(path: Path) -> None:
    required = {(module, metric) for module in RECEIVERS.values()
                for metric in ("latency", "packetSequenceForJitter")}
    found = set()
    with path.open("r", encoding="utf-8", errors="replace") as f:
        for line in f:
            if not line.startswith("vector "):
                continue
            fields = line.split()
            if len(fields) >= 4:
                module, metric = fields[2], fields[3].split(":", 1)[0]
                for suffix in RECEIVERS.values():
                    if module.endswith(suffix) and metric in {"latency", "packetSequenceForJitter"}:
                        found.add((suffix, metric))
    missing = sorted(required - found)
    require(not missing, f"missing receiver vectors: {missing}")


def validate_credit_stats(path: Path, treatment: str, profile: dict[str, int]) -> None:
    required=treatment in {"CBS_reduction11_sync", "D3_noTAS", "D3_TAS"}
    if not required:
        return
    observed=set()
    with gzip.open(path, "rt", encoding="utf-8", errors="replace") if path.suffix == ".gz" else path.open("r", encoding="utf-8", errors="replace") as f:
        for line in f:
            if line.startswith("scalar ") and " numCredits:" in line:
                fields=line.split()
                if len(fields)>=3:
                    # The module path before the statistic is a direct record of runtime CBS instances.
                    observed.add(fields[1])
    expected={"C4Instrumented."+key.split("/TC",1)[0]+".macLayer.queue.transmissionSelectionAlgorithm["+key.rsplit("TC",1)[1]+"]" for key in profile}
    require(observed==expected,
            f"runtime CBS instance set differs: missing={sorted(expected-observed)}, unexpected={sorted(observed-expected)}")


def execute_one(treatment: str, configname: str, historical: str, seed: int, calendar: Path,
                binary: Path, plugin: Path, inet: Path) -> None:
    run_id = f"{treatment}_{LOAD}_{ALIGNMENT}_seed{seed}"
    dest = OUT / "runs" / run_id
    existing = ledger().get(run_id)
    if existing:
        require(existing.get("calendar_sha256") == sha256(calendar), f"calendar mismatch for checkpointed {run_id}")
        saved = ROOT / existing["result_dir"]
        require((saved/"run_manifest.json").is_file() and list(saved.glob("*.vec.gz")) and list(saved.glob("*.sca.gz")),
                f"checkpoint says complete but audit artifacts are missing: {run_id}")
        return
    if dest.exists() and any(dest.iterdir()):
        archive = OUT / "interrupted_attempts" / f"{run_id}_{time.strftime('%Y%m%dT%H%M%S')}"
        archive.parent.mkdir(parents=True, exist_ok=True); dest.rename(archive)
        previous_status = status()
        prior_log = next(archive.glob("*.log"), None)
        log_text = prior_log.read_text(errors="replace") if prior_log else ""
        ned_failure = "Cannot canonicalize 'tests'" in log_text
        calendar_header_failure = "Invalid paired transient calendar header" in log_text
        module_lookup_failure = "Operation of getModuleByPath() has changed" in log_text
        clock_probe_failure = ("Clock precision target is missing/not SettableClock" in log_text or
                               "Clock precision target path not found" in log_text)
        absent_clock_failure = "Cannot cast nullptr to type 'inet::IClock *'" in log_text
        stream_mapping_failure = "Object nullptr has no member named 'destPort'" in log_text
        ned_package_failure = "Declared package 'zonal_ivn_tsn.applications' does not match expected package" in log_text
        atomic_json(archive/"attempt.json", {
            "execution_id": run_id,
            "status": "technical_initialization_failure" if ned_failure or calendar_header_failure or module_lookup_failure or clock_probe_failure or absent_clock_failure or stream_mapping_failure or ned_package_failure else "incomplete_attempt_preserved",
            "event_loop_started": (True if stream_mapping_failure else False) if ned_failure or calendar_header_failure or module_lookup_failure or clock_probe_failure or absent_clock_failure or stream_mapping_failure or ned_package_failure else None,
            "measurement_started": False if ned_failure or calendar_header_failure or module_lookup_failure or clock_probe_failure or absent_clock_failure or stream_mapping_failure or ned_package_failure else None,
            "diagnosis": (
                "NED search path incorrectly used relative 'tests' while the process cwd was simulations/; corrected to the repository-root tests directory."
                if ned_failure else
                "Calendar was written with CRLF, while TrafficPlan compares its header literally after std::getline; export is now LF and preflight validates the exact header bytes."
                if calendar_header_failure else
                "Probe/audit code used getModuleByPath() with a relative module path; OMNeT++ 6.4 changed that API to throw. The isolated runtime now uses findModuleByPath() and has been rebuilt."
                if module_lookup_failure else
                "ClockPrecisionProbe attempted clock lookup in the default initialization stage before the inherited network submodule tree was ready; it now resolves from the parent network at INITSTAGE_LAST. No simulation events or valid measurements were produced."
                if clock_probe_failure else
                "The run command relied on INI hasTimeSynchronization values, while INET's conditional clock submodules were absent at construction. It now passes the same explicit hasTimeSynchronization command-line overrides as the tested C4 fixed-profile runner. No simulation events or valid measurements were produced."
                if absent_clock_failure else
                "At 0.74 microseconds, an inherited unguarded stream mapping tried to read udp.destPort from a gPTP Pdelay packet. The local overlay now precedes each validation config so its has(udp) guard wins. No measurement was produced."
                if stream_mapping_failure else
                "The pilot-local copy duplicated NED files beneath the simulations NED root, causing package-path mismatch. Local runtime now contains only C++ sources and uses the preserved canonical NED root."
                if ned_package_failure else previous_status.get("message", "")
            ),
            "original_log": prior_log.name if prior_log else None,
        })
    dest.mkdir(parents=True, exist_ok=True)
    cmd = sim_command(treatment, configname, seed, dest, calendar, binary, plugin, inet)
    log_path = dest / f"{configname}.log"
    omnet = Path(os.environ.get("OMNETPP_ROOT", inet.parents[1])).resolve()
    env = os.environ.copy()
    env["INET_ROOT"] = str(inet); env["OMNETPP_ROOT"] = str(omnet)
    env["LD_LIBRARY_PATH"] = ":".join(x for x in (str(inet/"src"), str(omnet/"lib"), env.get("LD_LIBRARY_PATH", "")) if x)
    active = {"execution_id": run_id, "treatment": treatment, "seed": seed, "config": configname,
              "pid": None, "started_epoch": time.time(), "log": str(log_path.relative_to(ROOT))}
    update_status("running", active, "Sequential run; checkpoint after each successful treatment/seed")
    with log_path.open("w", encoding="utf-8") as log:
        proc = subprocess.Popen(cmd, cwd=SIM, env=env, stdout=log, stderr=subprocess.STDOUT,
                                start_new_session=True, preexec_fn=lambda: os.nice(10))
        active["pid"] = proc.pid; update_status("running", active)
        try:
            while proc.poll() is None:
                limits = preflight(runtime=True, allow_pid=proc.pid)
                active.update({"elapsed_s": round(time.time()-active["started_epoch"], 1),
                               "MemAvailable_GiB": limits["MemAvailable_GiB"], "free_disk_GiB": limits["free_disk_GiB"]})
                try:
                    with log_path.open("rb") as f:
                        f.seek(max(0, log_path.stat().st_size-65536)); tail=f.read().decode(errors="replace")
                    hits=PROGRESS_RE.findall(tail)
                    if hits:
                        sim_s, percent=hits[-1]; active["sim_time_s"]=float(sim_s); active["reported_percent"]=int(percent)
                except OSError:
                    pass
                update_status("running", active); time.sleep(5)
        except KeyboardInterrupt:
            os.killpg(proc.pid, signal.SIGTERM)
            try: proc.wait(timeout=15)
            except subprocess.TimeoutExpired: os.killpg(proc.pid, signal.SIGKILL); proc.wait()
            update_status("paused", message=f"User interruption; completed runs checkpointed; {run_id} attempt preserved")
            raise
        except BaseException:
            if proc.poll() is None:
                try: os.killpg(proc.pid, signal.SIGTERM)
                except ProcessLookupError: pass
                try: proc.wait(timeout=15)
                except subprocess.TimeoutExpired:
                    try: os.killpg(proc.pid, signal.SIGKILL)
                    except ProcessLookupError: pass
                    proc.wait()
            raise
    text=log_path.read_text(errors="replace")
    require(proc.returncode==0 and "Simulation time limit reached" in text and "End." in text,
            f"technical run failure for {run_id}; inspect {log_path}")
    vecs=list(dest.glob(f"{configname}-#*.vec")); scas=list(dest.glob(f"{configname}-#*.sca"))
    require(len(vecs)==1 and len(scas)==1, f"expected one .vec and one .sca for {run_id}; got {len(vecs)} vec/{len(scas)} sca")
    validate_vectors(vecs[0])
    validate_credit_stats(scas[0], treatment, load_profile())
    require((dest/"clock_precision.csv").is_file() and (dest/"clock_precision.csv").stat().st_size>100,
            f"clock precision evidence missing for {run_id}")
    require((dest/"packet_events.csv").is_file(), f"packet/gate trace output missing for {run_id}")
    manifest={"execution_id":run_id,"treatment":treatment,"treatment_reference":historical,"seed":seed,
        "load":LOAD,"alignment":ALIGNMENT,"config":configname,"measurement_s":[WARMUP_S,WARMUP_S+MEASURE_S],
        "drain_end_s":STOP_S,"calendar":str(calendar.relative_to(ROOT)),"calendar_sha256":sha256(calendar),
        "command":cmd,"binary_sha256":sha256(binary),"plugin_sha256":sha256(plugin),
        "runtime_manifest_sha256":sha256(HERE/"runtime/runtime_manifest.json"),
        "source_runtime_manifest_sha256":sha256(OLD/"runtime_manifest.json"),"technical_status":"valid",
        "pilot_is_P1_acceptance":False}
    atomic_json(dest/"run_manifest.json",manifest)
    for path in [*vecs,*scas,log_path]: compress_verified(path)
    append_ledger({"execution_id":run_id,"treatment":treatment,"treatment_reference":historical,
        "seed":seed,"load":LOAD,"alignment":ALIGNMENT,"calendar_sha256":sha256(calendar),
        "technical_status":"valid","result_dir":str(dest.relative_to(ROOT))})
    update_status("running",message=f"Completed {run_id}")


def protocol() -> dict:
    profile=load_profile()
    files=[ROOT/"simulations/omnetpp.ini",ROOT/"simulations/zonal/configs/base.ini",
        ROOT/"simulations/zonal/configs/topology.ini",ROOT/"simulations/zonal/configs/recording.ini",
        ROOT/"simulations/zonal/configs/catalog-bindings.ini",ROOT/"simulations/zonal/configs/classification.ini",
        ROOT/"simulations/zonal/configs/loads.ini",ROOT/"simulations/zonal/configs/aggregation.ini",
        ROOT/"simulations/zonal/configs/traffic.ini",
        ROOT/"simulations/zonal/configs/mechanisms/C0_strict_priority.ini",
        ROOT/"simulations/zonal/configs/mechanisms/C1_source_preshaping.ini",
        ROOT/"simulations/zonal/configs/mechanisms/C2_nominal_cbs.ini",
        ROOT/"simulations/zonal/configs/mechanisms/C2_nominal_rates.ini",
        ROOT/"simulations/zonal/configs/mechanisms/C3_calibrated_cbs.ini",
        ROOT/"simulations/zonal/configs/mechanisms/C3_calibrated_rates.ini",
        ROOT/"simulations/c4_official/C4Instrumented.ned",
        ROOT/"simulations/c4_official/RealClockTraceProbe.ned",
        ROOT/"simulations/c4_official/ClockPrecisionProbe.ned",
        HERE/"l2a1_ipdv.ini",HERE/"reduction11_profile_bps.json",
        ROOT/"simulations/campaigns/p1-v2-official-2026-10/results/calibration/C3_calibration.json",
        ROOT/"simulations/c4_official/C4_D3_absolute_profile.ini",
        ROOT/"simulations/campaigns/p1-v2-official-2026-10/c4_official/c4_official.ini",
        ROOT/"simulations/campaigns/p1-v2-official-2026-10/c4_official/matrix.csv",
        OLD/"runtime_manifest.json", HERE/"runtime/runtime_manifest.json",
        OLD/"runtime/src/applications/CatalogUdpApp.ned",
        HERE/"runtime/src/Makefile", HERE/"runtime/c4_plugin/Makefile",
        HERE/"runtime/src/common/TrafficAudit.cc",
        HERE/"runtime/c4_plugin/ClockPrecisionProbe.cc",
        HERE/"runtime/c4_plugin/RealClockTraceProbe.cc",
        HERE/"run_pilot.py", HERE/"analyze.py"]
    hashes={str(x.relative_to(ROOT)):sha256(x) for x in files}
    binary,plugin,_=runtime_paths();inet,omnet=check_environment()
    try: commit=subprocess.check_output(["git","rev-parse","HEAD"],cwd=ROOT,text=True).strip()
    except Exception: commit="unavailable"
    return {"pilot":"jitter_l2a1_determinism","exploratory":True,"diagnostic_only":True,
        "official_campaign_affected":False,"load":LOAD,"alignment":ALIGNMENT,"seeds":list(SEEDS),
        "warmup_s":WARMUP_S,"measurement_half_open_s":[WARMUP_S,WARMUP_S+MEASURE_S],"drain_s":DRAIN_S,
        "jobs":1,"treatments":[{"name":n,"config":c,"reference":r} for n,c,r in TREATMENTS],
        "primary_metric":"IPDV=latency(seq)-latency(seq-1); only adjacent received sequence IDs",
        "summaries":"absolute IPDV quantiles per flow per run/seed; paired deltas by seed, never packet-level inferential n",
        "clock_control":"same gPTP hierarchy, local oscillators/drifts and seed-specific RNG assignment in all five arms; common streaming transmitter/receiver",
        "common_drift_rng":"p1-v2-official-2026-10:C4:ConstantDriftOscillator:{seed}:{node}, U(-50,+50) ppm deterministic mapping",
        "profiles":{"CBS_reduction11_sync":profile,"D3_noTAS":d3_profile(),"D3_TAS":d3_profile()},
        "D3_GCL":{"period_us":100,"HPC":{"TC0-6":{"open_us":55,"offset_us":70},"TC7":{"open_us":30,"offset_us":0}},
            "CSW_eth1_to_eth3":{"TC0-6":{"open_us":55,"offset_us":69.324},"TC7":{"open_us":30,"offset_us":99.324}},
            "TAS_egresses":["HPC.eth[0]","CSW.eth[1]","CSW.eth[2]","CSW.eth[3]"],
            "D3_noTAS":"all gate schedules empty; gates initially open"},
        "limits":"Three short seeds at L2/A1 only; exploratory, no guarantee of continuous-time determinism or official P1 acceptance.",
        "input_sha256":hashes,"runtime_binary_sha256":sha256(binary),"runtime_plugin_sha256":sha256(plugin),
        "omnetpp_version":omnet_version(binary,inet,omnet),"inet_root":str(inet),"git_commit":commit}


def run(resume: bool) -> None:
    OUT.mkdir(parents=True,exist_ok=True)
    check=preflight(); lock=LOCK_PATH.open("a+")
    try: fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
    except BlockingIOError as e: raise RuntimeError("another run holds the L2/A1 pilot lock") from e
    rows=ledger()
    if rows and not resume: raise RuntimeError("pilot already has results; use run --resume")
    calendars=calendar_copies()
    p=protocol(); p["calendars"]=calendars
    encoded=json.dumps(p,sort_keys=True,separators=(",",":")).encode()
    p["contract_sha256"]=hashlib.sha256(encoded).hexdigest()
    protocol_path=OUT/"protocol.json"
    if protocol_path.exists():
        prior=json.loads(protocol_path.read_text())
        if prior.get("contract_sha256") != p["contract_sha256"]:
            previous_status = status()
            # Failed runs are moved to interrupted_attempts on resume; scan both
            # locations so a setup-only retry can amend the frozen protocol.
            attempts = list(OUT.glob("**/*.log"))
            failure_text = "\n".join(x.read_text(errors="replace") for x in attempts)
            known_technical_setup_failure = (
                "Cannot canonicalize 'tests'" in failure_text or
                "Invalid paired transient calendar header" in failure_text or
                "Operation of getModuleByPath() has changed" in failure_text or
                "Clock precision target is missing/not SettableClock" in failure_text or
                "Clock precision target path not found" in failure_text or
                "Cannot cast nullptr to type 'inet::IClock *'" in failure_text or
                "Object nullptr has no member named 'destPort'" in failure_text or
                "Declared package 'zonal_ivn_tsn.applications' does not match expected package" in failure_text
            )
            require(not rows and previous_status.get("status") == "failed" and known_technical_setup_failure,
                    "frozen protocol/input hashes differ from this checkout; refusing to mix runs")
            history = OUT / "protocol_history"
            history.mkdir(parents=True, exist_ok=True)
            archived = history / f"protocol_before_technical_fix_{prior.get('contract_sha256', 'unknown')[:12]}.json"
            if not archived.exists():
                shutil.copy2(protocol_path, archived)
            if "Invalid paired transient calendar header" in failure_text:
                correction = "Write paired calendar CSV with LF line endings; TrafficPlan compares the header literally after std::getline, so CRLF is invalid."
                reason = "SP_sync failed during TrafficPlan initialization because the generated calendar used CRLF line endings. No simulation events or valid runs were produced."
                amendment_name = "technical_amendment_calendar_lf.json"
            elif "Operation of getModuleByPath() has changed" in failure_text:
                correction = "Use OMNeT++ 6-compatible findModuleByPath() in the isolated clock probes and TrafficAudit, then rebuild the pilot-local binary and plugin."
                reason = "SP_sync failed during ClockPrecisionProbe initialization because the copied plugin used getModuleByPath() with a relative path under OMNeT++ 6.4. No simulation events or valid runs were produced."
                amendment_name = "technical_amendment_omnet6_module_lookup.json"
            elif "Declared package 'zonal_ivn_tsn.applications' does not match expected package" in failure_text:
                correction = "Use the preserved runtime/src as the canonical NED root and remove duplicate .ned files from the pilot-local C++ build copy."
                reason = "NED discovery found duplicate runtime definitions below the simulations root and inferred a different package path. No simulation events or valid runs were produced."
                amendment_name = "technical_amendment_ned_package_root.json"
            elif ("Clock precision target is missing/not SettableClock" in failure_text or
                  "Clock precision target path not found" in failure_text):
                correction = "Initialize ClockPrecisionProbe in INITSTAGE_LAST and resolve clock submodules from its parent network using explicit hierarchy traversal (HPC.clock, CSW.clock, and Z1/Z2/Z3.ZSW.clock); report missing paths and wrong module types separately. This changes only passive audit lookup."
                reason = "SP_sync failed during ClockPrecisionProbe initialization because its default initialization stage attempted clock lookup before the inherited network submodule tree was ready. No valid measurements were produced."
                amendment_name = "technical_amendment_clock_probe_hierarchy.json"
            elif "Object nullptr has no member named 'destPort'" in failure_text:
                correction = "Put the IPDV gPTP-safe mapping overlay before each inherited validation config, following the working C4GptpInstrumented precedence. This makes has(udp) guard access to udp.destPort for Pdelay packets."
                reason = "SP_sync reached the event loop but the inherited unguarded catalog mapping was selected for HPC and attempted to read udp.destPort from a gPTP Pdelay packet. The local configuration precedence is corrected; no valid measurement was produced."
                amendment_name = "technical_amendment_gptp_stream_filter_precedence.json"
            elif "Cannot cast nullptr to type 'inet::IClock *'" in failure_text:
                correction = "Pass explicit hasTimeSynchronization=true command-line options for HPC, CSW, and Z1/Z2/Z3.ZSW, matching the proven c4_fixed_L2_profile runner, so INET instantiates conditional SettableClock modules before probes initialize."
                reason = "SP_sync failed because a conditional node clock was absent when RealClockTraceProbe initialized. The existing INI already declared gPTP; the runtime command now pins the same clock-instantiation overrides used in successful C4 runs. No valid measurements were produced."
                amendment_name = "technical_amendment_explicit_clock_instantiation.json"
            else:
                correction = "Use the absolute repository-root tests directory in the shared NED search path and validate each NED directory during preflight."
                reason = "The first SP_sync attempt failed during NED loading because 'tests' was relative to simulations/. No simulation events or valid runs were produced."
                amendment_name = "technical_amendment_ned_path_fix.json"
            atomic_json(history / amendment_name, {
                "reason": reason,
                "old_contract_sha256": prior.get("contract_sha256"),
                "new_contract_sha256": p["contract_sha256"],
                "old_protocol_archive": str(archived.relative_to(ROOT)),
                "completed_valid_runs_at_amendment": 0,
                "measurement_or_model_parameters_changed": False,
                "change": correction,
            })
            atomic_json(protocol_path, p)
    else:
        atomic_json(protocol_path,p)
    atomic_json(OUT/"resource_preflight.json",check)
    update_status("running",message="Pilot running sequentially")
    try:
        profile=load_profile(); binary,plugin,_=runtime_paths(); inet,_=check_environment()
        for seed in SEEDS:
            calendar=OUT/"calendars"/f"L2_A1_seed{seed}_first10s.csv"
            for treatment,config,reference in TREATMENTS:
                preflight(runtime=True)
                execute_one(treatment,config,reference,seed,calendar,binary,plugin,inet)
        update_status("completed",message=f"All {EXPECTED} short diagnostic runs complete")
    except KeyboardInterrupt:
        update_status("paused",message="Interrupted; successful runs are checkpointed")
        raise
    except Exception as exc:
        update_status("failed",message=str(exc)); raise


def status() -> dict:
    path=OUT/"pilot_status.json"
    data=json.loads(path.read_text()) if path.is_file() else {"status":"not_started"}
    done=ledger(); data.update({"completed_runs":len(done),"expected_runs":EXPECTED,"remaining_runs":max(0,EXPECTED-len(done)),
        "completed_by_treatment":{name:sum(r["treatment"]==name for r in done.values()) for name,_,_ in TREATMENTS},
        "MemAvailable_GiB":round(mem_gib(),2),"free_disk_GiB":round(disk_gib(),2)})
    return data


def watch(interval: int, once: bool) -> None:
    require(1<=interval<=60,"watch interval must be 1..60 seconds")
    try:
        while True:
            state=status(); active=state.get("active") or {}; rows=ledger()
            if sys.stdout.isatty(): print("\033[2J\033[H",end="")
            print("L2/A1 IPDV DETERMINISM PILOT — terminal-only status (Ctrl+C closes view)")
            print(f"State {state.get('status','not_started')} | {state['completed_runs']}/{EXPECTED} complete | {state['remaining_runs']} remaining")
            print(f"Memory {state['MemAvailable_GiB']:.2f} GiB available | disk {state['free_disk_GiB']:.2f} GiB free")
            if active:
                print(f"Active: {active.get('execution_id')} | sim {active.get('sim_time_s','?')}/{STOP_S:.2f}s | elapsed {active.get('elapsed_s','?')}s")
            else: print(f"Active: none | {state.get('message','No run active')}")
            print("\nTreatment / seed       "+"  ".join(str(s) for s in SEEDS))
            for treatment,_,_ in TREATMENTS:
                cells=[]
                for seed in SEEDS:
                    rid=f"{treatment}_{LOAD}_{ALIGNMENT}_seed{seed}"
                    cells.append("RUN" if active.get("execution_id")==rid else " OK" if rid in rows else " --")
                print(f"{treatment:24s}"+"  ".join(cells))
            print("\nOK=validated/checkpointed; RUN=active; --=pending. Dashboard does not signal the simulator.")
            sys.stdout.flush()
            if once:return
            time.sleep(interval)
    except KeyboardInterrupt:
        print("\nDashboard closed; simulation was not affected.")


def main() -> None:
    parser=argparse.ArgumentParser(description=__doc__); sub=parser.add_subparsers(dest="action",required=True)
    sub.add_parser("preflight",help="read-only config/resource/process checks; starts no simulation")
    r=sub.add_parser("run",help="run five short arms over three paired seeds, serially");r.add_argument("--resume",action="store_true")
    w=sub.add_parser("watch",help="terminal-only read-only progress view");w.add_argument("--interval",type=int,default=5);w.add_argument("--once",action="store_true")
    sub.add_parser("status")
    args=parser.parse_args()
    if args.action=="preflight":print(json.dumps(preflight(),indent=2))
    elif args.action=="run":run(args.resume)
    elif args.action=="watch":watch(args.interval,args.once)
    else:print(json.dumps(status(),indent=2))


if __name__=="__main__":
    try: main()
    except Exception as exc:
        print(f"ERROR: {exc}",file=sys.stderr); raise SystemExit(2)
