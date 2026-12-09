#!/usr/bin/env python3
"""Safe, sequential IPDV pilot runner plus read-only progress panel."""
from __future__ import annotations

import argparse
import csv
import fcntl
import gzip
import hashlib
import http.server
import json
import os
import re
import shutil
import signal
import socketserver
import statistics
import subprocess
import sys
import threading
import time
import webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
SIM = ROOT / "simulations"
HERE = Path(__file__).resolve().parent
OUT = HERE / "results_ipdv_v4"
SEEDS = (1001, 1002, 1003)
LOAD, ALIGNMENT = "L0", "A0"
WARMUP, MEASUREMENT, DRAIN = 1, 10, 0.05
TREATMENTS = (
    ("C0_SP", "C0", "Validate_C0_L0_A0"),
    ("C1_preshaping", "C1", "Validate_C1_L0_A0"),
    ("C2_CBS_reduction11", "C3", "Validate_C2_L0_A0"),
    ("C3_CBS_TAS_D3", "C4", "Validate_C4_L0_A0"),
)
FLOWS = (2, 5, 6, 7, 8, 9, 10)
RECEIVER_MODULES = {
    2: "HPC.app[1]", 5: "HPC.app[4]", 6: "HPC.app[5]", 7: "HPC.app[6]",
    8: "BRAKE1.app[0]", 9: "BRAKE2.app[0]", 10: "BRAKE3.app[0]",
}
MEM_PRE_GIB, MEM_RUNTIME_GIB, DISK_PRE_GIB, DISK_RUNTIME_GIB = 8.0, 6.0, 45.0, 40.0
EXPECTED_RUNS = len(SEEDS) * len(TREATMENTS)
LOCK_PATH = OUT / ".pilot.lock"
EVENT_PROGRESS_RE = re.compile(
    r"^\*\* Event #\d+\s+t=([0-9]+(?:\.[0-9]+)?(?:e[+-]?\d+)?)"
    r".*?\s(\d{1,3})% completed", re.I | re.M)


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def atomic_json(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with tmp.open("w", encoding="utf-8") as stream:
        json.dump(value, stream, indent=2, sort_keys=True)
        stream.write("\n"); stream.flush(); os.fsync(stream.fileno())
    tmp.replace(path)


def mem_gib() -> float:
    try:
        for line in Path("/proc/meminfo").read_text().splitlines():
            if line.startswith("MemAvailable:"):
                return int(line.split()[1]) / (1024 ** 2)
    except OSError:
        pass
    return 0.0


def disk_gib() -> float:
    return shutil.disk_usage(ROOT).free / (1024 ** 3)


def process_table() -> list[tuple[int, str]]:
    found = []
    proc = Path("/proc")
    watched_commands = {"run_campaign.py", "run_c4_campaign.py", "run_c4_priority_campaign.py",
                        "run_official_campaign.py"}
    watched_binaries = {"zonal-ivn-tsn", "opp_run", "opp_run_dbg"}
    if not proc.is_dir():
        return found
    for entry in proc.iterdir():
        if not entry.name.isdigit():
            continue
        try:
            argv = [part.decode(errors="replace") for part in (entry / "cmdline").read_bytes().split(b"\0") if part]
            comm = (entry / "comm").read_text().strip()
        except OSError:
            continue
        if not argv:
            continue
        # Match process identity, not arbitrary command-line text: sandbox
        # wrappers include the repository path and must not look like runners.
        if comm in watched_binaries or any(Path(arg).name in watched_commands for arg in argv):
            found.append((int(entry.name), " ".join(argv)))
    return found


def official_campaign_conflicts(ignore_pids: set[int] | None = None) -> list[str]:
    ignore_pids = ignore_pids or set()
    conflicts = []
    for pid, cmd in process_table():
        # The pilot's own child is launched after this check and has a distinct
        # results path; any pre-existing simulator or campaign runner blocks it.
        if pid not in ignore_pids and "run_pilot.py" not in cmd:
            conflicts.append(f"PID {pid}: {cmd[:220]}")
    return conflicts


def safety_check(*, runtime: bool = False, allow_pid: int | None = None,
                 separate_machine: bool = False) -> None:
    conflicts = official_campaign_conflicts({allow_pid} if allow_pid else set())
    if conflicts:
        raise RuntimeError("another OMNeT++/campaign process is active on this host; pilot refused:\n" + "\n".join(conflicts))
    c4_checkpoint = ROOT / "simulations/campaigns/p1-v2-official-2026-10/c4_official/results/C4/checkpoint.json"
    if c4_checkpoint.is_file():
        try:
            state = json.loads(c4_checkpoint.read_text())
            active = state.get("active") or {}
            pid = int(active.get("pid") or 0)
            if state.get("status") == "running" and pid:
                cmd_path = Path(f"/proc/{pid}/cmdline")
                cmd = cmd_path.read_bytes().replace(b"\0", b" ").decode(errors="replace") if cmd_path.is_file() else ""
                if "zonal-ivn-tsn" in cmd or "run_c4_campaign.py" in cmd:
                    raise RuntimeError(f"official C4 is live on this host (PID {pid}); pilot refused")
                if not separate_machine:
                    raise RuntimeError("C4 checkpoint still says running but its PID is not verifiable here; use another machine with --separate-machine or wait for C4 to finish")
        except (OSError, ValueError, json.JSONDecodeError):
            if not separate_machine:
                raise RuntimeError("cannot verify C4 checkpoint; refusing pilot launch on this host")
    m, d = mem_gib(), disk_gib()
    min_mem = MEM_RUNTIME_GIB if runtime else MEM_PRE_GIB
    min_disk = DISK_RUNTIME_GIB if runtime else DISK_PRE_GIB
    if m < min_mem:
        raise RuntimeError(f"only {m:.2f} GiB MemAvailable; pilot requires >= {min_mem:.1f} GiB")
    if d < min_disk:
        raise RuntimeError(f"only {d:.2f} GiB free disk; pilot requires >= {min_disk:.1f} GiB")


def rows_from_csv(path: Path) -> list[dict]:
    with path.open(newline="", encoding="utf-8") as stream:
        return list(csv.DictReader(stream))


def ensure_calendars() -> dict:
    matrix_path = ROOT / "simulations/campaigns/p1-v2-official-2026-10/c4_official/matrix.csv"
    if not matrix_path.is_file():
        raise RuntimeError("official paired calendar matrix is missing")
    matrix = rows_from_csv(matrix_path)
    result = {}
    calendar_root = OUT / "calendars"
    calendar_root.mkdir(parents=True, exist_ok=True)
    for seed in SEEDS:
        row = next((r for r in matrix if r["load"] == LOAD and r["alignment"] == ALIGNMENT and int(r["seed"]) == seed), None)
        if row is None:
            raise RuntimeError(f"official calendar not indexed for {LOAD}/{ALIGNMENT}/seed{seed}")
        source = SIM / row["calendar_file"]
        if not source.is_file() or sha256(source) != row["calendar_file_sha256"]:
            raise RuntimeError(f"source calendar missing/hash mismatch for seed {seed}: {source}")
        calendar_rows = rows_from_csv(source)
        first_ten = [r for r in calendar_rows if int(r["block"]) < MEASUREMENT]
        if len(first_ten) != 2 * MEASUREMENT:
            raise RuntimeError(f"seed {seed} calendar does not contain both F21/F22 events for each of 10 blocks")
        target = calendar_root / f"{LOAD}_{ALIGNMENT}_seed{seed}_first10s.csv"
        header = "flow,block,signature,start,duration,volume_bytes,volume_layer\n"
        with target.open("w", encoding="utf-8", newline="") as stream:
            stream.write(header)
            for r in first_ten:
                stream.write(",".join(r[k] for k in ("flow", "block", "signature", "start", "duration", "volume_bytes", "volume_layer")) + "\n")
            stream.flush(); os.fsync(stream.fileno())
        result[str(seed)] = {
            "source": str(source.relative_to(ROOT)), "source_sha256": sha256(source),
            "source_signature": row["calendar_signature"], "source_events": len(calendar_rows),
            "pilot": str(target.relative_to(ROOT)), "pilot_sha256": sha256(target), "pilot_events": len(first_ten),
        }
    atomic_json(OUT / "calendar_manifest.json", result)
    return result


def load_calibrated_profile_l0() -> dict[tuple[str, int], int]:
    calibration = ROOT / "simulations/campaigns/p1-v2-official-2026-10/results/calibration/C3_calibration.json"
    if not calibration.is_file():
        raise RuntimeError("frozen reduction_11 calibration record is missing")
    data = json.loads(calibration.read_text())
    if data.get("status") != "frozen_and_accepted" or data.get("final_profile_id") != "reduction_11":
        raise RuntimeError("campaign calibration is not the accepted reduction_11 profile")
    sys.path.insert(0, str(ROOT / "scripts/catalog"))
    import generate_cbs
    nominal = generate_cbs.nominal_reservations(generate_cbs.read_flows())
    ratios = data["frozen_candidate_to_nominal_ratios"]
    profile = {}
    for key, ratio in ratios.items():
        egress, tc_text = key.rsplit("/TC", 1); tc = int(tc_text)
        base = nominal[(0, egress, tc)]["bps"]
        profile[(egress, tc)] = round(base * float(ratio))
    return profile


def provenance_hashes() -> dict[str, str]:
    rels = (
        "simulations/omnetpp.ini", "simulations/zonal/configs/catalog-bindings.ini",
        "simulations/zonal/configs/topology.ini", "simulations/zonal/configs/classification.ini", "simulations/zonal/configs/loads.ini",
        "simulations/zonal/configs/aggregation.ini", "simulations/zonal/configs/traffic.ini",
        "simulations/zonal/configs/mechanisms/C0_strict_priority.ini",
        "simulations/zonal/configs/mechanisms/C1_source_preshaping.ini",
        "simulations/zonal/configs/mechanisms/C2_nominal_cbs.ini",
        "simulations/zonal/configs/mechanisms/C2_nominal_rates.ini",
        "simulations/zonal/configs/mechanisms/C3_calibrated_cbs.ini",
        "simulations/campaigns/p1-v2-official-2026-10/results/calibration/C3_calibration.json",
        "simulations/c4_official/C4_D3_absolute_profile.ini",
        "simulations/c4_official/C4Instrumented.ned",
        "simulations/campaigns/p1-v2-official-2026-10/c4_official/c4_official.ini",
        "simulations/pilot/jitter_ipdv_screen/ipdv_recording.ini",
        "simulations/pilot/jitter_ipdv_screen/ipdv_recording_c4.ini",
        "simulations/pilot/jitter_ipdv_screen/run_pilot.py",
    )
    result = {rel: sha256(ROOT / rel) for rel in rels}
    try:
        result["git_commit"] = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
    except (OSError, subprocess.CalledProcessError):
        result["git_commit"] = "unavailable"
    return result


def c4_drift(seed: int, node: str) -> float:
    word = int.from_bytes(hashlib.sha256(
        f"p1-v2-official-2026-10:C4:ConstantDriftOscillator:{seed}:{node}".encode()).digest()[:8], "big")
    return -50.0 + 100.0 * word / (2**64 - 1)


PILOT_RECORDING_INI = HERE / "ipdv_recording.ini"
PILOT_RECORDING_C4_INI = HERE / "ipdv_recording_c4.ini"


def pilot_config_from_base(config: str) -> str:
    return {
        "Validate_C0_L0_A0": "IPDV_C0",
        "Validate_C1_L0_A0": "IPDV_C1",
        "Validate_C2_L0_A0": "IPDV_C2",
    }[config]


def validate_required_vectors(vec_path: Path) -> None:
    """Refuse a run unless all selected receiver latency/sequence vectors exist."""
    found: set[tuple[str, str]] = set()
    with vec_path.open("r", encoding="utf-8", errors="replace") as stream:
        for line in stream:
            if not line.startswith("vector "):
                continue
            fields = line.split()
            if len(fields) < 4:
                continue
            module, statistic = fields[2], fields[3].split(":", 1)[0]
            for suffix in RECEIVER_MODULES.values():
                if module.endswith(suffix) and statistic in {"latency", "packetSequenceForJitter"}:
                    found.add((suffix, statistic))
    missing = sorted((module, metric) for module in RECEIVER_MODULES.values()
                     for metric in ("latency", "packetSequenceForJitter")
                     if (module, metric) not in found)
    if missing:
        details = ", ".join(f"{module}:{metric}" for module, metric in missing)
        raise RuntimeError(f"required IPDV vectors were not emitted in {vec_path.name}: {details}")


def common_command(executable: Path, config: str, seed: int, result_rel: str, calendar: Path) -> list[str]:
    inet = Path(os.environ["INET_ROOT"]).resolve()
    # Put the isolated source tree first.  The simulation root (.) recursively
    # contains this pilot directory; placing it first makes OMNeT++ resolve the
    # copied NED files through runtime/src instead of their nested path below
    # simulations/pilot/..., which would infer the wrong package name.
    return [str(executable), "-u", "Cmdenv", "-n", f"{HERE/'runtime/src'}:.:{ROOT/'tests'}:{inet/'src'}",
        "-f", "omnetpp.ini", "-f", str(PILOT_RECORDING_INI), "-c", pilot_config_from_base(config),
        "--cmdenv-express-mode=true", "--cmdenv-event-banners=false",
        f"--seed-set={seed}", f"--result-dir={result_rel}", f"--sim-time-limit={WARMUP+MEASUREMENT+DRAIN:.2f}s",
        f"--warmup-period={WARMUP}s", f"--*.trafficPlan.warmup={WARMUP}s",
        f"--*.trafficPlan.measurement={MEASUREMENT}s", "--*.trafficPlan.traceReleases=true",
        f'--*.trafficPlan.transientCalendarFile="{calendar.relative_to(SIM).as_posix()}"',
        ]


def command_for(treatment: str, seed: int, dest: Path, calendar: Path, profile: dict) -> tuple[list[str], str]:
    runtime_manifest = HERE / "runtime_manifest.json"
    if not runtime_manifest.is_file():
        raise RuntimeError("isolated pilot binary missing; run the prepare command first")
    if not PILOT_RECORDING_INI.is_file():
        raise RuntimeError(f"pilot recording overlay is missing: {PILOT_RECORDING_INI}")
    if not PILOT_RECORDING_C4_INI.is_file():
        raise RuntimeError(f"C4 pilot recording overlay is missing: {PILOT_RECORDING_C4_INI}")
    binary = HERE / json.loads(runtime_manifest.read_text())["isolated_binary"]
    result_rel = dest.relative_to(SIM).as_posix()
    if treatment == "C3_CBS_TAS_D3":
        campaign = ROOT / "simulations/campaigns/p1-v2-official-2026-10/c4_official"
        plugin = HERE / json.loads((HERE / "runtime_manifest.json").read_text())["isolated_plugin"]
        command = [str(binary), "-u", "Cmdenv", "-n", f"{HERE/'runtime/src'}:.:c4_official:{ROOT/'tests'}:{Path(os.environ['INET_ROOT']).resolve()/'src'}",
            "-f", "omnetpp.ini", "-f", "c4_official/C4_D3_absolute_profile.ini",
            "-f", str((campaign/"c4_official.ini").relative_to(SIM)),
            "-f", str(PILOT_RECORDING_C4_INI), "-c", "IPDV_C3",
            "-l", str(plugin), "--cmdenv-express-mode=true", "--cmdenv-event-banners=false",
            f"--seed-set={seed}", f"--result-dir={result_rel}",
            "--network=zonal_ivn_tsn.simulations.c4_official.C4Instrumented",
            f"--sim-time-limit={WARMUP+MEASUREMENT+DRAIN:.2f}s", f"--warmup-period={WARMUP}s",
            f"--*.trafficPlan.warmup={WARMUP}s", f"--*.trafficPlan.measurement={MEASUREMENT}s",
            f'--*.trafficPlan.transientCalendarFile="{calendar.relative_to(SIM).as_posix()}"',
            f'--*.realClockTrace.outputFile="{(dest/"packet_events.csv").resolve()}"',
            f'--*.clockPrecision.outputFile="{(dest/"clock_precision.csv").resolve()}"',
            f"--*.clockPrecision.stopAt={WARMUP+MEASUREMENT+DRAIN:.2f}s",
            "--*.realClockTrace.packetTraceStride=256", "--*.realClockTrace.gateTraceUntil=1ms",
            "--*.realClockTrace.traceQueueStates=false", "--*.realClockTrace.traceCreditStates=false",
            "--**.transmissionGate[*].gateState.result-recording-modes=-vector",
            "--**.transmissionGate[*].guardBandState.result-recording-modes=-vector",
            "--**.clock.emitClockTimeInterval=1ms"]
        # Match the frozen C4 seed-specific physical clock drifts and GCL values.
        for node in ("HPC", "CSW", "Z1.ZSW", "Z2.ZSW", "Z3.ZSW"):
            command.append(f"--*.{node}.clock.oscillator.driftRate={c4_drift(seed,node):.12f}ppm")
        for port in ("HPC.eth[0]", "CSW.eth[1]", "CSW.eth[2]", "CSW.eth[3]"):
            for tc in range(8):
                gate = f"C4Instrumented.{port}.macLayer.queue.transmissionGate[{tc}]"
                durations = "[30us,70us]" if tc == 7 else "[55us,45us]"
                offset = ("99.324us" if port.startswith("CSW.") else "0us") if tc == 7 else ("69.324us" if port.startswith("CSW.") else "70us")
                command.extend((f"--{gate}.durations={durations}", f"--{gate}.offset={offset}"))
        # The pilot child config has its own output prefix while preserving
        # the historical C4 validation config as its parent.
        return command, "IPDV_C3"

    if treatment == "C0_SP":
        config = "Validate_C0_L0_A0"
    elif treatment == "C1_preshaping":
        config = "Validate_C1_L0_A0"
    else:
        config = "Validate_C2_L0_A0"
    command = common_command(binary, config, seed, result_rel, calendar)
    if treatment == "C2_CBS_reduction11":
        for (egress, tc), bps in sorted(profile.items()):
            command.append(f"--*.{egress}.macLayer.queue.transmissionSelectionAlgorithm[{tc}].idleSlope={bps}bps")
        command.append("--**.numCredits.result-recording-modes=max,min,timeavg")
    return command, pilot_config_from_base(config)


def read_ledger() -> dict[str, dict]:
    path = OUT / "ledger.jsonl"
    rows = {}
    if path.exists():
        for line in path.read_text().splitlines():
            if line.strip():
                row = json.loads(line); rows[row["execution_id"]] = row
    return rows


def write_status(status: str, *, active: dict | None = None, message: str = "") -> None:
    ledger = read_ledger()
    atomic_json(OUT / "pilot_status.json", {
        "pilot": "jitter_ipdv_screen", "status": status, "message": message,
        "expected_runs": EXPECTED_RUNS, "completed_runs": len(ledger),
        "active": active, "completed_ids": sorted(ledger), "seeds": list(SEEDS),
        "treatments": [x[0] for x in TREATMENTS], "updated_local": time.strftime("%Y-%m-%d %H:%M:%S"),
        "MemAvailable_GiB": round(mem_gib(), 2), "free_disk_GiB": round(disk_gib(), 2),
    })


def append_ledger(row: dict) -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    with (OUT / "ledger.jsonl").open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(row, sort_keys=True) + "\n"); stream.flush(); os.fsync(stream.fileno())


def is_preflight_config_failure(dest: Path) -> bool:
    logs = list(dest.glob("*.log"))
    if not logs:
        return False
    contents = [log.read_text(errors="replace") for log in logs]
    return all("No such config:" in text and "** Event #" not in text for text in contents)


def compress_file(path: Path) -> None:
    if not path.is_file() or path.suffix == ".gz":
        return
    tmp = path.with_suffix(path.suffix + ".gz.tmp")
    with path.open("rb") as src, gzip.open(tmp, "wb", compresslevel=5) as dst:
        shutil.copyfileobj(src, dst, 1024 * 1024)
    if sha256_uncompressed(tmp) != sha256(path):
        tmp.unlink(missing_ok=True); raise RuntimeError(f"compression verification failed: {path}")
    tmp.replace(path.with_suffix(path.suffix + ".gz")); path.unlink()


def sha256_uncompressed(path: Path) -> str:
    h = hashlib.sha256()
    with gzip.open(path, "rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def run_one(treatment: str, config: str, seed: int, calendar: Path, profile: dict,
            separate_machine: bool) -> None:
    exec_id = f"{treatment}_{LOAD}_{ALIGNMENT}_seed{seed}"
    old = read_ledger().get(exec_id)
    dest = OUT / "runs" / exec_id
    if old:
        if old.get("calendar_sha256") != sha256(calendar):
            raise RuntimeError(f"checkpoint calendar mismatch for {exec_id}")
        saved = ROOT / old["result_dir"]
        if not (saved / "run_manifest.json").is_file() or not list(saved.glob("*.vec.gz")) or not list(saved.glob("*.sca.gz")):
            raise RuntimeError(f"completed checkpoint for {exec_id} is missing required audit artifacts; refusing silent skip")
        return
    if dest.exists() and any(dest.iterdir()):
        # Preserve every failed attempt. A config lookup failure before the
        # simulator starts is a preflight defect, not a simulation/replacement.
        startup_config_error = is_preflight_config_failure(dest)
        archive_name = "preflight_attempts" if startup_config_error else "failed_attempts"
        earlier = list((OUT / "failed_attempts").glob(f"{exec_id}_*")) if (OUT / "failed_attempts").exists() else []
        if archive_name == "failed_attempts" and earlier:
            raise RuntimeError(f"{exec_id} already used its one technical replacement; incomplete artifacts are preserved at {dest}")
        stamp = time.strftime("%Y%m%dT%H%M%S")
        archive = OUT / archive_name / f"{exec_id}_{stamp}"
        archive.parent.mkdir(parents=True, exist_ok=True); dest.rename(archive)
        atomic_json(archive / "attempt.json", {"status": "preflight_config_failure_preserved" if startup_config_error else "incomplete_attempt_preserved",
            "execution_id": exec_id, "counts_against_simulation_replacement": not startup_config_error})
    dest.mkdir(parents=True, exist_ok=True)
    rel = dest.relative_to(SIM).as_posix()
    command, resolved_config = command_for(treatment, seed, dest, calendar, profile)
    instrumented_ned = HERE / "runtime/src/applications/CatalogUdpApp.ned"
    if not instrumented_ned.is_file():
        raise RuntimeError("isolated instrumented NED is missing; rerun prepare after updating instrumentation")
    ned_text = instrumented_ned.read_text(encoding="utf-8")
    if "@statistic[latency](unit=s; record=vector,histogram; interpolationmode=none);" not in ned_text or \
            "@statistic[packetSequenceForJitter](unit=1; record=vector; interpolationmode=none);" not in ned_text:
        raise RuntimeError("runtime NED does not enable latency and sequence vectors; rerun run_pilot.py prepare")
    active = {"execution_id": exec_id, "config": resolved_config, "seed": seed, "pid": None,
              "started_epoch": time.time(), "log": str((dest/f"{resolved_config}.log").relative_to(ROOT))}
    log_path = dest / f"{resolved_config}.log"
    env = os.environ.copy()
    inet = str(Path(os.environ["INET_ROOT"]).resolve())
    omnet = os.environ.get("OMNETPP_ROOT", "")
    env["LD_LIBRARY_PATH"] = ":".join(filter(None, [str(Path(inet)/"src"), str(Path(omnet)/"lib") if omnet else "", env.get("LD_LIBRARY_PATH", "")]))
    write_status("running", active=active)
    with log_path.open("w", encoding="utf-8") as log:
        proc = subprocess.Popen(command, cwd=SIM, env=env, stdout=log, stderr=subprocess.STDOUT,
                                start_new_session=True, preexec_fn=lambda: os.nice(10))
        active["pid"] = proc.pid; write_status("running", active=active)
        try:
            while proc.poll() is None:
                try:
                    safety_check(runtime=True, allow_pid=proc.pid, separate_machine=separate_machine)
                except RuntimeError as exc:
                    os.killpg(proc.pid, signal.SIGTERM)
                    try: proc.wait(timeout=10)
                    except subprocess.TimeoutExpired:
                        os.killpg(proc.pid, signal.SIGKILL); proc.wait()
                    raise RuntimeError(f"pilot stopped at resource guard: {exc}") from exc
                active["elapsed_s"] = round(time.time() - active["started_epoch"], 1)
                active["MemAvailable_GiB"] = round(mem_gib(), 2)
                active["free_disk_GiB"] = round(disk_gib(), 2)
                try:
                    with log_path.open("rb") as stream:
                        stream.seek(max(0, log_path.stat().st_size - 65536))
                        tail = stream.read().decode(errors="replace")
                    hits = EVENT_PROGRESS_RE.findall(tail)
                    if hits:
                        value, percent = hits[-1]
                        active["sim_time_s"] = float(value)
                        active["sim_time_percent"] = min(100.0, max(0.0, 100*active["sim_time_s"]/(WARMUP+MEASUREMENT+DRAIN)))
                        active["simulator_reported_percent"] = int(percent)
                except OSError:
                    pass
                write_status("running", active=active)
                time.sleep(5)
        except KeyboardInterrupt:
            os.killpg(proc.pid, signal.SIGTERM)
            try: proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                os.killpg(proc.pid, signal.SIGKILL); proc.wait()
            write_status("paused", message=f"Interrupted by user; {exec_id} is preserved as an incomplete attempt")
            raise
        except BaseException:
            # Any monitor/runtime exception must not orphan the simulator child.
            if proc.poll() is None:
                try: os.killpg(proc.pid, signal.SIGTERM)
                except ProcessLookupError: pass
                try: proc.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    try: os.killpg(proc.pid, signal.SIGKILL)
                    except ProcessLookupError: pass
                    proc.wait()
            raise
    log_text = log_path.read_text(errors="replace")
    if proc.returncode != 0 or "Simulation time limit reached" not in log_text or "End." not in log_text:
        raise RuntimeError(f"technical run failure for {exec_id}; inspect {log_path}")
    vecs = list(dest.glob(f"{resolved_config}-#*.vec"))
    scas = list(dest.glob(f"{resolved_config}-#*.sca"))
    if not vecs or not scas:
        raise RuntimeError(f"missing raw .vec/.sca artifacts for {exec_id}")
    if len(vecs) != 1:
        raise RuntimeError(f"expected one vector file for {exec_id}, found {len(vecs)}")
    validate_required_vectors(vecs[0])
    # Store exact input command and hashes before compressing source artifacts.
    atomic_json(dest / "run_manifest.json", {"execution_id": exec_id, "treatment": treatment,
        "historical_config": config, "pilot_config": resolved_config,
        "seed": seed, "load": LOAD, "alignment": ALIGNMENT,
        "measurement": [WARMUP, WARMUP+MEASUREMENT], "drain_end": WARMUP+MEASUREMENT+DRAIN,
        "calendar": str(calendar.relative_to(ROOT)), "calendar_sha256": sha256(calendar),
        "command": command, "binary_sha256": sha256(Path(command[0])),
        "source_instrumentation_manifest": str((HERE/"runtime_manifest.json").relative_to(ROOT)),
        "source_hashes": json.loads((HERE/"runtime_manifest.json").read_text()).get("base_source_sha256"),
        "technical_status": "valid", "pilot_is_P1_acceptance": False})
    for path in [*vecs, *scas, log_path]: compress_file(path)
    historical = next(x[1] for x in TREATMENTS if x[0] == treatment)
    append_ledger({"execution_id": exec_id, "treatment": treatment, "historical_treatment": historical,
        "config": config, "pilot_config": resolved_config,
        "seed": seed, "load": LOAD, "alignment": ALIGNMENT, "calendar_sha256": sha256(calendar),
        "technical_status": "valid", "result_dir": str(dest.relative_to(ROOT))})
    write_status("running", message=f"Completed {exec_id}")


def run_pilot(resume: bool, separate_machine: bool) -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    safety_check(separate_machine=separate_machine)
    lock = LOCK_PATH.open("a+")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError as exc:
        raise RuntimeError("another jitter pilot runner already holds the pilot lock") from exc
    runtime = HERE / "runtime_manifest.json"
    if not runtime.is_file():
        raise RuntimeError("run `run_pilot.py prepare` first")
    calendars = ensure_calendars()
    profile = load_calibrated_profile_l0()
    if read_ledger() and not resume:
        raise RuntimeError("pilot results already exist; use `run --resume` to continue without repeating completed runs")
    profile_table = {f"{e}/TC{tc}": value for (e, tc), value in sorted(profile.items())}
    atomic_json(OUT / "profile_reduction11_L0.json", profile_table)
    runtime_data = json.loads(runtime.read_text())
    atomic_json(OUT / "protocol.json", {"pilot": "jitter_ipdv_screen", "exploratory": True,
        "capture_revision": 4,
        "official_campaign_affected": False, "treatments": [x[0] for x in TREATMENTS],
        "historic_mapping": {x[0]: x[1] for x in TREATMENTS}, "loads": [LOAD], "alignments": [ALIGNMENT],
        "seeds": list(SEEDS), "warmup_s": WARMUP, "measurement_s": MEASUREMENT, "drain_s": DRAIN,
        "metric": "IPDV(seq)=one_way_delay(seq)-one_way_delay(seq-1), only adjacent delivered source sequence numbers",
        "measurement_window_s": [WARMUP, WARMUP+MEASUREMENT],
        "flows": list(FLOWS), "calendars": calendars, "profile_reduction11_L0_bit_s": profile_table,
        "profile_reduction11_l0_sha256": hashlib.sha256(json.dumps(profile_table,sort_keys=True).encode()).hexdigest(),
        "input_hashes": provenance_hashes(), "runtime_binary_sha256": runtime_data.get("isolated_binary_sha256"),
        "runtime_plugin_sha256": runtime_data.get("isolated_plugin_sha256"),
        "acceptance": "No P1 viability inference; compare per-run IPDV distributions across paired seeds and report loss/gaps/deadline misses.",
        "separate_machine_confirmation": separate_machine,
        "resource_policy": {"jobs": 1, "min_mem_before_GiB": MEM_PRE_GIB, "min_mem_during_GiB": MEM_RUNTIME_GIB,
                            "min_disk_before_GiB": DISK_PRE_GIB, "min_disk_during_GiB": DISK_RUNTIME_GIB}})
    write_status("running", message="Pilot running sequentially")
    try:
        for seed in SEEDS:
            calendar = OUT / "calendars" / f"{LOAD}_{ALIGNMENT}_seed{seed}_first10s.csv"
            for treatment, _, config in TREATMENTS:
                safety_check(separate_machine=separate_machine)
                run_one(treatment, config, seed, calendar, profile, separate_machine)
        write_status("completed", message="All 12 short diagnostic runs completed")
    except KeyboardInterrupt:
        write_status("paused", message="Pilot interrupted; completed runs are checkpointed")
        raise
    except Exception as exc:
        write_status("failed", message=str(exc))
        raise


def snapshot() -> dict:
    status_path = OUT / "pilot_status.json"
    current = json.loads(status_path.read_text()) if status_path.is_file() else {
        "pilot": "jitter_ipdv_screen", "status": "not_started", "expected_runs": EXPECTED_RUNS, "completed_runs": 0}
    ledger = read_ledger()
    current["completed_runs"] = len(ledger)
    current["expected_runs"] = EXPECTED_RUNS
    current["remaining_runs"] = max(0, EXPECTED_RUNS-len(ledger))
    current["completed_by_treatment"] = {t[0]: sum(1 for r in ledger.values() if r["treatment"] == t[0]) for t in TREATMENTS}
    current["MemAvailable_GiB"] = round(mem_gib(), 2); current["free_disk_GiB"] = round(disk_gib(), 2)
    return current


def print_terminal_dashboard() -> None:
    """Render one lightweight, read-only snapshot for the terminal watcher."""
    state = snapshot()
    ledger = read_ledger()
    active = state.get("active") or {}
    active_id = active.get("execution_id")
    by_id = {row.get("execution_id"): row for row in ledger.values()}

    if sys.stdout.isatty():
        sys.stdout.write("\033[2J\033[H")
    else:
        print("\n" + "=" * 72)

    print("IPDV JITTER PILOT — LIVE STATUS (read-only; Ctrl+C closes this view)")
    print(f"State: {state.get('status', 'not_started')} | "
          f"Completed: {state.get('completed_runs', 0)}/{state.get('expected_runs', EXPECTED_RUNS)} | "
          f"Remaining: {state.get('remaining_runs', EXPECTED_RUNS)}")
    print(f"Resources: MemAvailable {state.get('MemAvailable_GiB', 0):.2f} GiB | "
          f"Free disk {state.get('free_disk_GiB', 0):.2f} GiB")

    if active_id:
        percent = active.get("sim_time_percent")
        sim_time = active.get("sim_time_s")
        reported_percent = active.get("simulator_reported_percent")
        log_rel = active.get("log")
        if log_rel:
            log_path = ROOT / log_rel
            try:
                with log_path.open("rb") as stream:
                    stream.seek(max(0, log_path.stat().st_size - 65536))
                    tail = stream.read().decode(errors="replace")
                hits = EVENT_PROGRESS_RE.findall(tail)
                if hits:
                    value, shown_percent = hits[-1]
                    sim_time, reported_percent = float(value), int(shown_percent)
                    percent = 100.0 * sim_time / (WARMUP + MEASUREMENT + DRAIN)
            except OSError:
                pass
        progress = f"{reported_percent}%" if isinstance(reported_percent, int) else (
            f"{percent:.0f}%" if isinstance(percent, (int, float)) else "progress pending")
        sim_text = (f" | sim {sim_time:.3f}/{WARMUP+MEASUREMENT+DRAIN:.3f}s"
                    if isinstance(sim_time, (int, float)) else "")
        elapsed = active.get("elapsed_s")
        elapsed_text = f" | elapsed {elapsed:.0f}s" if isinstance(elapsed, (int, float)) else ""
        print(f"Active: {active_id} | {progress}{sim_text}{elapsed_text}")
    else:
        message = state.get("message") or "No active simulation"
        print(f"Active: none | {message}")

    print("\nTreatment / seed      " + "  ".join(str(seed) for seed in SEEDS))
    print("-" * (23 + 6 * len(SEEDS)))
    for treatment, _, _ in TREATMENTS:
        cells = []
        for seed in SEEDS:
            exec_id = f"{treatment}_{LOAD}_{ALIGNMENT}_seed{seed}"
            if exec_id == active_id:
                mark = "RUN"
            elif exec_id in by_id:
                mark = " OK "
            else:
                mark = "  - "
            cells.append(mark)
        print(f"{treatment:22s}" + "".join(f"{cell:>6s}" for cell in cells))
    print("\nLegend: OK = completed and checkpointed; RUN = active; - = not completed")
    print(f"Updated: {state.get('updated_local', 'unknown')}")
    sys.stdout.flush()


def watch_terminal(interval: int, once: bool) -> None:
    """Poll only the small pilot checkpoint and ledger; starts no server."""
    if not 1 <= interval <= 60:
        raise RuntimeError("watch interval must be between 1 and 60 seconds")
    try:
        while True:
            print_terminal_dashboard()
            if once:
                return
            time.sleep(interval)
    except KeyboardInterrupt:
        print("\nDashboard closed; simulation was not signalled or modified.")


class PanelHandler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/status.json":
            payload = json.dumps(snapshot()).encode()
            self.send_response(200); self.send_header("Content-Type", "application/json"); self.send_header("Content-Length", str(len(payload))); self.end_headers(); self.wfile.write(payload); return
        html = """<!doctype html><meta charset=utf-8><meta http-equiv=refresh content=3><title>IPDV pilot</title>
<style>body{font:16px system-ui;margin:2rem;background:#f5f7fa;color:#17202a}main{max-width:850px;margin:auto;background:white;padding:1.5rem;border-radius:12px}progress{width:100%;height:24px}pre{white-space:pre-wrap;background:#eef2f5;padding:1rem;border-radius:8px}</style>
<main><h1>IPDV pilot progress</h1><p>Read-only status panel; auto-refreshes every 3 s.</p><progress id=p max=12 value=0></progress><h2 id=count></h2><pre id=details>Loading…</pre></main>
<script>async function tick(){try{let x=await(await fetch('/status.json',{cache:'no-store'})).json();p.value=x.completed_runs||0;count.textContent=`${x.completed_runs||0} / ${x.expected_runs||12} completed — ${x.status||'not started'}`;details.textContent=JSON.stringify(x,null,2)}catch(e){details.textContent=String(e)}}tick();setInterval(tick,3000)</script>""".encode("utf-8")
        self.send_response(200); self.send_header("Content-Type", "text/html; charset=utf-8"); self.send_header("Content-Length", str(len(html))); self.end_headers(); self.wfile.write(html)
    def log_message(self, *_): pass


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    prepare = sub.add_parser("prepare", help="build private instrumented binary; refuses active simulator processes")
    prepare.add_argument("--separate-machine", action="store_true", help="confirm preparation is on a different machine while official C4 remains active elsewhere")
    run = sub.add_parser("run", help="run the 12-run pilot sequentially")
    run.add_argument("--resume", action="store_true", help="skip completed ledger entries")
    run.add_argument("--separate-machine", action="store_true", help="confirm the pilot runs on a different machine from active official C4")
    panel = sub.add_parser("panel", help="open read-only live progress panel")
    panel.add_argument("--open", action="store_true")
    watch = sub.add_parser("watch", help="show lightweight live progress in this terminal; no web server")
    watch.add_argument("--interval", type=int, default=5, help="refresh interval in seconds (default: 5)")
    watch.add_argument("--once", action="store_true", help="print one snapshot and exit")
    sub.add_parser("status", help="print current pilot status")
    args = parser.parse_args()
    if args.action == "prepare":
        safety_check(separate_machine=args.separate_machine)
        subprocess.run([sys.executable, str(HERE / "instrument_source.py")], check=True)
    elif args.action == "run":
        run_pilot(args.resume, args.separate_machine)
    elif args.action == "status":
        print(json.dumps(snapshot(), indent=2))
    elif args.action == "watch":
        watch_terminal(args.interval, args.once)
    else:
        address = ("127.0.0.1", 8765)
        if args.open: webbrowser.open(f"http://{address[0]}:{address[1]}")
        class Server(socketserver.ThreadingTCPServer): allow_reuse_address = True
        with Server(address, PanelHandler) as server:
            print(f"Read-only pilot panel: http://{address[0]}:{address[1]}")
            try: server.serve_forever()
            except KeyboardInterrupt: print("Panel stopped; no simulation was affected.")


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        print(f"ERROR: {error}", file=sys.stderr)
        raise SystemExit(2)
