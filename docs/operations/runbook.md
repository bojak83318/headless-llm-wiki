# Operations Runbook

**System:** Headless LLM-Wiki  
**Milestone:** Beta  
**Specifications:** 01 (Immutability), 05 (Assurance & Governance)

---

## 1. Forensic Verification — Manual Manifest-Chain Audit

Use `WikiRebuilder` to perform offline chain audits and verify Merkle integrity.

### 1.1 Prerequisites

- Python 3.10+ environment with `src/` on `PYTHONPATH`
- Read access to immutable blob store (`objects/sha256/`)
- Read access to manifest store (`manifests/<id>/`)
- Known pinned genesis hash

### 1.2 Full Chain Audit

```bash
# Audit current head manifest
python -m src.main rebuild $(cat repo/refs/current)

# Programmatic — full crawl
python3 -c "
from src.main import WikiRebuilder
r = WikiRebuilder('./repo')
result = r.rebuild(cat('repo/refs/current').strip())
print(f'Depth: {result[\"chain_verification\"][\"depth\"]}')
print(f'Genesis match: {result[\"chain_verification\"][\"genesis_matches_pin\"]}')
print(f'Blobs verified: {result[\"reconstruction\"][\"blob_count\"]}')
"
```

### 1.3 Audit Steps (Manual)

| Step | Action | Expected Outcome |
|------|--------|-----------------|
| 1 | Load manifest and verify canonical hash | `manifest_hash == sha256(canonical(manifest.json))` |
| 2 | Verify signature on `manifest.json.sig` | All signatures valid against trusted Ed25519 keys |
| 3 | Traverse parent chain | Sequence strictly decreasing, no gaps |
| 4 | Verify each parent manifest hash | `parent_manifest.hash == sha256(canonical(parent_manifest))` |
| 5 | Verify blob set in each manifest | All blob hashes + sizes match `objects/sha256/<hash>` |
| 6 | Confirm genesis matches pin | Crawled genesis hash == configured pinned value |
| 7 | Check for chain forks | No sibling manifests at same sequence; single parent path |

### 1.4 Suspicious Findings Log

All discrepancies MUST be recorded in `audit/findings/<date>/` and include:
- Manifest hash and sequence
- Expected vs actual value
- Evidence artifact binding (control_id, evidence_id)
- Timestamp of detection

---

## 2. Incident Response — SecurityError (Genesis Mismatch)

### 2.1 Detection Signals

- `WikiRebuilder` returns `genesis_matches_pin: false`
- Manifest signature verification fails (`signature mismatch` or `unknown key_id`)
- Chain fork detected (multiple manifests at same sequence)
- Blob hash/size mismatch during verification
- Unauthorized Key ID usage in signature

### 2.2 Severity Classification

| Severity | Criterion | SLA |
|----------|-----------|-----|
| **Critical** | Genesis mismatch, chain fork, unauthorized key usage | <1 hour |
| **High** | Signature failure, blob hash mismatch, manifest hash mismatch | <24 hours |
| **Medium** | Missing evidence artifact, non-PASS control status | <72 hours |
| **Low** | Documentation gap, stale provenance metadata | <7 days |

### 2.3 Revocation and Isolation Procedure

**Step 1: Detect and Verify (T+0 — T+15min)**
1. Confirm alert via manual `WikiRebuilder` chain crawl (Section 1.2).
2. Identify root manifest hash and impacted chain depth.
3. Classify severity per Section 2.2.

**Step 2: Isolate (T+15min — T+30min)**
1. Block publication pipeline:
   ```bash
   # Remove current ref to prevent further reads
   mv repo/refs/current repo/refs/quarantined-$(date +%s)
   ```
2. Suspend CI/CD deployment triggers.
3. Rotate `refs/current` to last known-good manifest (if available via `refs/previous`).

**Step 3: Revoke (T+30min — T+60min)**
1. Revoke compromised key IDs in verifier trust store:
   ```json
   {
     "revoked_key_ids": ["ed25519-prod-2026q2"],
     "revoked_at": "2026-05-13T12:30:00Z",
     "reason": "genesis_mismatch_detected",
     "authorized_by": "security-team-signoff"
   }
   ```
2. Update verifier hard-coded permitted key ID list (removing revoked IDs).
3. Regenerate evidence artifacts for affected control IDs with `REVOKED` status.

**Step 4: Investigate (T+1h — T+24h)**
1. Dump full evidence trail for compromised chain segment.
2. Reconstruct blobs from quarantined manifests vs trusted backups.
3. Determine root cause: key compromise, CI pipeline bypass, storage-layer tampering.
4. Preserve full chain and evidence for forensic review (7-year retention per Spec 05).

**Step 5: Remediate and Recover**
1. Bootstrap new chain with new genesis and new key material (per Spec 01 §11.3).
2. Re-ingest all content through clean pipeline with full validation.
3. Re-sign all evidence artifacts with new control-plane key.
4. Update pinned genesis hash and permitted key IDs.
5. Verify full chain before returning to production.

### 2.4 Post-Incident Requirements

- Document incident report with timeline, root cause, and remediation actions in `docs/incidents/`.
- Update control traceability matrix with incident-linked evidence artifacts.
- Trigger annual independent assessor review if not already scheduled.

---

## 3. SLA Tracking — High-Severity Remediation

Per Spec 05 §3.2, all **High**-severity findings MUST be remediated within **24 hours**.

### 3.1 Monitoring Procedure

1. **Continuous Scanning**: `WikiRebuilder` full-chain audit runs every 6 hours via cron/systemd timer.
   ```cron
   0 */6 * * * /usr/local/bin/audit-chain --repo /var/lib/wiki-repo --output /var/log/audit
   ```
2. **Alerting**: Any non-PASS verification result triggers alert to `#security-oncall` channel.
3. **Ticketing**: Automated ticket creation in tracking system with severity, manifest hash, and detection timestamp.

### 3.2 Remediation Timeline

| Phase | Max Duration | Owner |
|-------|-------------|-------|
| Detection → Triage | 1 hour | On-call engineer |
| Triage → Root Cause | 4 hours | Security team |
| Root Cause → Fix Deployed | 12 hours | Engineering team |
| Fix → Verification | 4 hours | QA/Verification |
| Verification → Closure | 3 hours | Compliance officer |
| **Total** | **<24 hours** | — |

### 3.3 Escalation

| Threshold | Action |
|-----------|--------|
| Remediation exceeds 12h | Escalate to engineering lead |
| Remediation exceeds 18h | Escalate to CTO |
| Remediation exceeds 24h | **Critical compliance breach** — block all publication, notify independent assessor |

### 3.4 Remediation Evidence Log

Every High finding MUST produce:

1. **Detection artifact**: Audit log entry with timestamp and manifest hash.
2. **Investigation artifact**: Root cause analysis document.
3. **Fix artifact**: Signed evidence artifact proving corrective control is active.
4. **Verification artifact**: `WikiRebuilder` rebuild result showing PASS status.
5. **Closure artifact**: Compliance officer sign-off with timestamp.

All artifacts stored in `evidence/remediation/<control_id>/` with 7-year retention.

---

## 4. Tools Reference

| Tool | Path | Purpose |
|------|------|---------|
| `WikiRebuilder` | `src/main.py` (class) | Deterministic state reconstruction and chain verification |
| `rebuild()` | `WikiRebuilder.rebuild()` | Fetch manifest, verify chain, reconstruct blobs |
| `BlobStore` | `src/publication/blob_store.py` | CAS read/write with immutability enforcement |
| `ManifestWriter` | `src/publication/manifest.py` | Canonical JSON + manifest chain creation |
| `canonicalize_json` | `src/publication/manifest.py` | RFC 8785 JCS canonicalization |
