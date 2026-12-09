#!/usr/bin/env python3
"""Create a private instrumented source copy for the IPDV pilot."""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
HERE = Path(__file__).resolve().parent
RUNTIME = HERE / "runtime"
PRIVATE_SRC = RUNTIME / "src"
PRIVATE_PLUGIN = RUNTIME / "c4_plugin"
SELECTED = {2, 5, 6, 7, 8, 9, 10}


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def instrument_copy() -> dict:
    source = ROOT / "src"
    if PRIVATE_SRC.exists():
        shutil.rmtree(PRIVATE_SRC)
    shutil.copytree(source, PRIVATE_SRC, ignore=shutil.ignore_patterns(
        "*.o", "*.d", "*.gcda", "*.gcno", "Makefile", "zonal-ivn-tsn"))

    header = PRIVATE_SRC / "applications/CatalogUdpApp.h"
    cc = PRIVATE_SRC / "applications/CatalogUdpApp.cc"
    ned = PRIVATE_SRC / "applications/CatalogUdpApp.ned"
    htext, ctext, ntext = header.read_text(), cc.read_text(), ned.read_text()
    expected_h = "simsignal_t sentSignal,receivedSignal,latencySignal,imageCompletionLatencySignal;"
    expected_c = 'sentSignal=registerSignal("packetSent");receivedSignal=registerSignal("packetReceived");latencySignal=registerSignal("latency");'
    expected_n = "@signal[latency](type=simtime_t);"
    expected_stat = "@statistic[latency](unit=s; record=histogram; interpolationmode=none);"
    if expected_h not in htext or expected_c not in ctext or expected_n not in ntext:
        raise RuntimeError("CatalogUdpApp source differs from audited base; refusing a fuzzy instrumentation patch")

    htext = htext.replace(expected_h,
        "simsignal_t sentSignal,receivedSignal,latencySignal,imageCompletionLatencySignal,packetSequenceForJitterSignal;", 1)
    ctext = ctext.replace(expected_c,
        expected_c + 'packetSequenceForJitterSignal=registerSignal("packetSequenceForJitter");', 1)
    old_latency = "simtime_t latency=simTime()-created;maxLatency=std::max(maxLatency,latency);\n            emit(latencySignal,latency);"
    new_latency = ("simtime_t latency=simTime()-created;maxLatency=std::max(maxLatency,latency);\n"
        "            if(flow->id==2 || flow->id==5 || flow->id==6 || flow->id==7 || flow->id==8 || flow->id==9 || flow->id==10)\n"
        "                emit(packetSequenceForJitterSignal, static_cast<intval_t>(seq));\n"
        "            emit(latencySignal,latency);")
    if old_latency not in ctext:
        raise RuntimeError("latency emission site changed; refusing to instrument the wrong event")
    ctext = ctext.replace(old_latency, new_latency, 1)
    if expected_stat not in ntext:
        raise RuntimeError("latency statistic declaration changed; refusing an invalid NED patch")
    ntext = ntext.replace(expected_n, expected_n + "\n        @signal[packetSequenceForJitter](type=long);", 1)
    ntext = ntext.replace(expected_stat,
        "@statistic[latency](unit=s; record=vector,histogram; interpolationmode=none);" +
        "\n        @statistic[packetSequenceForJitter](unit=1; record=vector; interpolationmode=none);", 1)
    header.write_text(htext); cc.write_text(ctext); ned.write_text(ntext)
    plugin_source = ROOT / "simulations/c4_official/plugin"
    if PRIVATE_PLUGIN.exists():
        shutil.rmtree(PRIVATE_PLUGIN)
    shutil.copytree(plugin_source, PRIVATE_PLUGIN,
                    ignore=shutil.ignore_patterns("build", "Makefile", "*.o", "*.d", "*.so"))
    return {
        "base_source_sha256": {str(p.relative_to(ROOT)): sha256(p) for p in
            (ROOT/"src/applications/CatalogUdpApp.h", ROOT/"src/applications/CatalogUdpApp.cc", ROOT/"src/applications/CatalogUdpApp.ned")},
        "instrumented_source_sha256": {str(p.relative_to(HERE)): sha256(p) for p in (header, cc, ned)},
        "selected_flow_ids": sorted(SELECTED),
        "instrumentation": "Receiver emits sequence and one-way latency in the same simulation event; only copied source is patched.",
        "base_plugin_source_sha256": {str(p.relative_to(ROOT)): sha256(p) for p in
            plugin_source.glob("*") if p.is_file() and p.suffix in (".cc", ".ned")},
    }


def run_monitored(command: list[str], cwd: Path, env: dict) -> None:
    proc = subprocess.Popen(command, cwd=cwd, env=env, start_new_session=True,
                            preexec_fn=lambda: os.nice(10))
    try:
        while proc.poll() is None:
            available = 0.0
            for line in Path("/proc/meminfo").read_text().splitlines():
                if line.startswith("MemAvailable:"):
                    available = int(line.split()[1]) / (1024 ** 2); break
            free_disk = shutil.disk_usage(ROOT).free / (1024 ** 3)
            if available < 6.0 or free_disk < 40.0:
                proc.terminate()
                try: proc.wait(timeout=10)
                except subprocess.TimeoutExpired: proc.kill(); proc.wait()
                raise RuntimeError(f"isolated build stopped by safety guard: MemAvailable={available:.2f} GiB, disk={free_disk:.2f} GiB")
            time.sleep(5)
    except KeyboardInterrupt:
        proc.terminate()
        try: proc.wait(timeout=10)
        except subprocess.TimeoutExpired: proc.kill(); proc.wait()
        raise
    if proc.returncode:
        raise subprocess.CalledProcessError(proc.returncode, command)


def main() -> None:
    inet_root = Path(os.environ.get("INET_ROOT", ""))
    if not inet_root.is_dir() or not (inet_root / "src/inet/common/INETDefs.h").is_file():
        raise SystemExit("Set INET_ROOT to the INET 4.7.0 source directory")
    if not shutil.which("opp_makemake") or not shutil.which("make"):
        raise SystemExit("Load OMNeT++ 6.4.0 setenv before preparing the pilot")
    info = instrument_copy()
    args = ["opp_makemake", "-f", "--deep", "-o", "zonal-ivn-tsn", "-DINET_IMPORT",
            f"-I{inet_root/'src'}", f"-L{inet_root/'src'}", "-lINET$(D)"]
    subprocess.run(args, cwd=PRIVATE_SRC, check=True)
    env = os.environ.copy(); env["MODE"] = "release"; env["BUILD_JOBS"] = "1"
    run_monitored(["make", "MODE=release", "-j1"], PRIVATE_SRC, env)
    binary = PRIVATE_SRC / "zonal-ivn-tsn"
    if not binary.is_file():
        raise RuntimeError("isolated binary was not produced")
    info["isolated_binary"] = str(binary.relative_to(HERE))
    info["isolated_binary_sha256"] = sha256(binary)
    info["inet_root"] = str(inet_root.resolve())
    plugin_args = ["opp_makemake", "-f", "--make-so", "-o", "c4realclockprobe", "-O", "build",
                   f"-I{inet_root/'src'}", f"-L{inet_root/'src'}", "-lINET"]
    subprocess.run(plugin_args, cwd=PRIVATE_PLUGIN, check=True)
    run_monitored(["make", "-j1"], PRIVATE_PLUGIN, env)
    plugin = PRIVATE_PLUGIN / "libc4realclockprobe.so"
    if not plugin.is_file():
        raise RuntimeError("isolated C4 probe plugin was not produced")
    info["isolated_plugin"] = str(plugin.relative_to(HERE))
    info["isolated_plugin_sha256"] = sha256(plugin)
    (HERE / "runtime_manifest.json").write_text(json.dumps(info, indent=2, sort_keys=True) + "\n")
    print(f"Prepared isolated binary: {binary}\nSHA-256: {info['isolated_binary_sha256']}")


if __name__ == "__main__":
    main()
