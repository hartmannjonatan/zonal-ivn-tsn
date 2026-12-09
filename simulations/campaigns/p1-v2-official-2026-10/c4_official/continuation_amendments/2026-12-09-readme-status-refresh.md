# C4 continuation amendment: refresh operator README status

Date: 2026-12-09 (America/Sao_Paulo)
Snapshot: `c4-d3-fee029e1ee116b48`

## Reason

The C4 matrix completed 180/180 positions on 2026-12-08. The root simulation
index and C4 operator README still described the earlier 90/180 technical
pause. Their current status text now records the completed matrix, the separate
C1/C2 transfer still missing from this checkout, the L3 triage exclusion, and
the fact that completion does not set `official_c4_validated`.

## Scope and hashes

Only documentation changed; the frozen treatment, workload, CBS/GCL settings,
clock model, source code, acceptance rules, manifest, ledger, and checkpoint
were not modified.

| File | Frozen SHA-256 | Reviewed current SHA-256 |
|---|---|---|
| `simulations/README.md` | `1ecaaa99646beb24bb3dbe2df993ccb4d527c64779e6bfa21dd526735bfeabcb` | `841c3c7c88c6132b64d1be5cbe73165f797fd4bd51016a2bce1feadecc8a157e` |
| `simulations/campaigns/p1-v2-official-2026-10/c4_official/README.md` | `d3d544454ff0f1f29c6f40794cd3fb28ebaeb69d7e998d4623f788fbf682f1bb` | `79a696e8bd7e5d000464505d7b882677faace492d822a4b7bab5c39430b17eb1` |

The continuation wrapper accepts only these exact current hashes while mapping
them back to the two frozen documentation hashes for snapshot verification.
No simulation was run for this amendment.
