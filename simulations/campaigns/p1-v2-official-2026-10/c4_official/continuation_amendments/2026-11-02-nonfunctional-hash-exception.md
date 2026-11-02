# C4 continuation amendment: reviewed nonfunctional hash exceptions

Date: 2026-11-02 (America/Sao_Paulo)
Snapshot retained: `c4-d3-fee029e1ee116b48`
Authorization: user directed continuation without recovering the two original file versions, noting that the differences are documentation/runner housekeeping and do not affect results.

## Scope

The frozen snapshot lists 269 input-file hashes. Static preflight found only these two mismatches:

| Path | Frozen SHA-256 | Reviewed current SHA-256 | Assessment |
|---|---|---|---|
| `simulations/campaigns/p1-v2-official-2026-10/c4_official/README.md` | `d3d544454ff0f1f29c6f40794cd3fb28ebaeb69d7e998d4623f788fbf682f1bb` | `2cdc7aa1094fdbcb33b8015d2dff7cb3d9c231a4defd2cca5f7d867e33682b59` | Documentation-only edits: resume guidance, status note, and output-retention description. No simulator configuration or result data. |
| `simulations/campaigns/p1-v2-official-2026-10/run_campaign.py` | `e7c8244fab437b0e15b23905176afda0ed03970f9c8090c04bedd6684da3ab56` | `5f5e11e2e8cac0024afacda50bef1d058ccf928ccc9877a549ae532864d81a2d` | Adds a stricter completion-marker check to the C0-C3 raw-run reuse path. The standalone C4 runner does not call that function; C3 is already complete. No C4 treatment, workload, model, or acceptance rule changes. |

The diffs were inspected. The C4 README changes only prose. The C0-C3 runner change prevents a signal-terminated run from being mistaken for a normally completed run on resume. Neither affects the already-frozen C4 simulation path.

## Integrity controls

Do not edit `manifest.json`, `snapshot_sha256`, `snapshot_id`, the C4 ledger, or the checkpoint to work around this mismatch. `continue_c4_nonfunctional_amendment.py` accepts only the two exact current hashes above and only snapshot `c4-d3-fee029e1ee116b48`. It temporarily maps those two reviewed files back to their recorded frozen hashes during the stock snapshot verification. It still checks the other 267 local inputs, all external runtime dependencies, the frozen snapshot digest, calendar signatures, resource floor, lock, and normal runner checks. The manifest and prior result identities remain unchanged.

If either current file changes again, the wrapper refuses to run. Review a new amendment before changing its allowlist. The ordinary C4 runner remains unmodified and is invoked by the wrapper; no simulation is started by `--preflight-only`.

The reviewed wrapper SHA-256 is `0693ac5a6bc16dd85e07480b567117068fc646dc3ac229287942a7c10f1e0075`.

## Failed position and continuation

At the reviewed checkpoint, 90/180 positions are valid. `C4_L1_A0_seed1022` has one technical-interruption record; its log ends with OMNeT++ reporting `SIGINT or SIGTERM received` at simulated time 4.756700676 s. It is not a valid performance result. The normal `--resume` path preserves/archives the incomplete attempt and retries that same matrix position within the existing per-position replacement rule. No ledger row is removed or modified.

Commands are provided in the campaign operator guide. Run the preflight-only mode first and start the continuation only if it passes.
