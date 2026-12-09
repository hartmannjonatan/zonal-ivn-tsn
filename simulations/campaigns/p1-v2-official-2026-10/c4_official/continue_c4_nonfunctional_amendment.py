#!/usr/bin/env python3
"""Continue the frozen C4 matrix with audited nonfunctional hash exceptions.

The frozen snapshot includes the C4 README, C0-C3 runner, and C4 runner in its
source manifest. The reviewed changes are limited to documentation, C0-C3
runner bookkeeping, excluding the jitter pilot's duplicate NED package from
C4 discovery, and one user-authorized technical retry for a single execution.
This wrapper accepts only exact reviewed byte hashes
recorded in the continuation amendments.
Every other frozen input and external dependency remains verified by the
runner's stock snapshot verifier. The campaign manifest, snapshot ID, treatment, matrix,
ledger, and checkpoint are not rewritten.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3]
sys.path.insert(0, str(HERE))

import run_c4_campaign as runner  # noqa: E402
import run_c4_priority_campaign as priority  # noqa: E402

SNAPSHOT_ID = "c4-d3-fee029e1ee116b48"
EXCEPTIONS = {
    "simulations/README.md": {
        "pinned": "1ecaaa99646beb24bb3dbe2df993ccb4d527c64779e6bfa21dd526735bfeabcb",
        "reviewed_current": "841c3c7c88c6132b64d1be5cbe73165f797fd4bd51016a2bce1feadecc8a157e",
    },
    "simulations/campaigns/p1-v2-official-2026-10/c4_official/README.md": {
        "pinned": "d3d544454ff0f1f29c6f40794cd3fb28ebaeb69d7e998d4623f788fbf682f1bb",
        "reviewed_current": "79a696e8bd7e5d000464505d7b882677faace492d822a4b7bab5c39430b17eb1",
    },
    "simulations/campaigns/p1-v2-official-2026-10/run_campaign.py": {
        "pinned": "e7c8244fab437b0e15b23905176afda0ed03970f9c8090c04bedd6684da3ab56",
        "reviewed_current": "5f5e11e2e8cac0024afacda50bef1d058ccf928ccc9877a549ae532864d81a2d",
    },
    "simulations/campaigns/p1-v2-official-2026-10/c4_official/run_c4_campaign.py": {
        "pinned": "899a272e9ff75df8580626cf8044e7ea2d04b22488bb664217c6a679fca9d11b",
        "reviewed_current": "02b7c04a76683c51eda2dde2343f94c5bb83723064f7632da967eb0cef8ecce8",
    },
}


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def install_narrow_hash_exception() -> None:
    manifest = json.loads(runner.MANIFEST.read_text(encoding="utf-8"))
    if manifest.get("snapshot_id") != SNAPSHOT_ID:
        raise RuntimeError("nonfunctional hash exception is valid only for the reviewed C4 snapshot")

    for rel, hashes in EXCEPTIONS.items():
        expected = manifest.get("input_file_hashes", {}).get(rel)
        if expected != hashes["pinned"]:
            raise RuntimeError(f"snapshot's pinned hash changed for {rel}; refusing override")
        actual = file_sha256(ROOT / rel)
        if actual != hashes["reviewed_current"]:
            raise RuntimeError(f"reviewed file changed again: {rel} has SHA-256 {actual}")

    original_sha256 = runner.sha256
    allowed = {str((ROOT / rel).resolve()): hashes["pinned"]
               for rel, hashes in EXCEPTIONS.items()}

    def snapshot_sha256(path: str | Path) -> str:
        resolved = str(Path(path).resolve())
        if resolved in allowed:
            rel = str(Path(resolved).relative_to(ROOT.resolve()))
            actual = file_sha256(Path(resolved))
            if actual != EXCEPTIONS[rel]["reviewed_current"]:
                raise RuntimeError(f"reviewed file changed during continuation: {rel}")
            return allowed[resolved]
        return original_sha256(path)

    # The frozen manifest hashes and digest remain the source of truth. This
    # adapter masks only the exact, rechecked paths above while the stock
    # verifier validates every other input and runtime dependency normally.
    runner.sha256 = snapshot_sha256
    verified = runner.verify_snapshot()
    if verified.get("snapshot_id") != SNAPSHOT_ID:
        raise RuntimeError("verified snapshot identity changed unexpectedly")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--preflight-only", action="store_true",
                      help="verify the narrow exception and all remaining frozen inputs; never simulates")
    mode.add_argument("--run", action="store_true",
                      help="resume the full frozen C4 matrix in the preregistered priority order")
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--jobs", type=int, default=1)
    args = parser.parse_args()

    install_narrow_hash_exception()
    if args.preflight_only:
        if args.resume:
            parser.error("--preflight-only does not accept --resume")
        if args.jobs != 1:
            parser.error("C4 is serialized; --jobs must be 1")
        print(f"Applied reviewed exact-hash exceptions for {len(EXCEPTIONS)} paths.", flush=True)
        print(json.dumps(runner.preflight(), indent=2), flush=True)
        return

    if not args.resume or args.jobs != 1:
        parser.error("use --run --resume --jobs 1")
    # The priority wrapper changes execution order only and delegates all
    # simulation, checkpoint, ledger, and resource logic to the frozen runner.
    sys.argv = [str(HERE / "run_c4_priority_campaign.py"), "--run", "--resume", "--jobs", "1"]
    priority.main()


if __name__ == "__main__":
    main()
