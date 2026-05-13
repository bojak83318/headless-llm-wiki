# Immutable Object & Manifest Specification for Headless LLM-Wiki
**Status:** Final / Stable  
**Version:** 1.0.0  
**Audience:** Storage, indexing, deployment, and verification implementers  
**Normative Language:** The key words MUST, MUST NOT, SHOULD, MAY are to be interpreted as in RFC 2119.

---

## 1. Scope and Goals

This specification defines:

1. A content-addressed storage (CAS) hierarchy using SHA-256 at `objects/sha256/<hash>`.
2. A canonical JSON manifest format with:
   - schema versioning,
   - immutable blob arrays,
   - `parent_manifest` hash chaining,
   - provenance metadata.
3. A detached signature mechanism (`manifest.json.sig`) for tamper-evidence and trust.
4. Merkle-style chain semantics across manifests.
5. Atomic deployment using rename/symlink swap.
6. Full verifier behavior, including crawl-back to genesis.

This spec is designed for a **headless** publishing pipeline where content is assembled offline and served read-only.

---

## 2. Content-Addressed Storage Layout

## 2.1 Directory Layout

```text
repo-root/
  objects/
    sha256/
      <64-lowercase-hex>               # immutable blob bytes
  manifests/
    <manifest-id>/                      # deployment unit (staging/build artifact)
      manifest.json
      manifest.json.sig
      manifest.json.c14n               # optional cached canonical bytes used for signing
  refs/
    current                             # atomic pointer (symlink or file) to active manifest-id
    previous                            # optional rollback pointer
  keys/
    trusted/
      <keyid>.pub                       # verifier trust anchors (public keys)
```

## 2.2 Object Path Rules

- Every blob MUST be stored at:
  - `objects/sha256/<hex>`
- `<hex>` MUST be exactly 64 lowercase hex chars.
- Object content MUST be immutable.
- Blob bytes hash:
  - `sha256(blob_bytes) == <hex>`

## 2.3 Optional Fan-out (Implementation Note)

For large stores, implementations MAY physically fan out:
`objects/sha256/ab/cd/<fullhash>`, while logical identifiers remain full hash.  
If used, manifest object references still use the full SHA-256 hex digest only.

---

## 3. Manifest Model

A manifest is an immutable commit-like object describing a complete publication state.

- The manifest is itself hashed (`manifest_hash`) over canonical JSON bytes.
- Each manifest references zero or one `parent_manifest`.
- Each manifest references zero or more blobs.
- Sequence of manifests forms an append-only chain.

This gives a Merkle-like history:
- leaf-like content objects (blobs),
- internal commit objects (manifests) linked by digest.

---

## 4. Canonical JSON and Hashing Requirements

## 4.1 Canonicalization

Before hashing/signing, manifest JSON MUST be canonicalized deterministically:

1. Canonicalization algorithm MUST be **RFC 8785 JSON Canonicalization Scheme (JCS)** exactly; alternate, custom, or "equivalent profile" canonicalizers MUST NOT be used.
2. Canonicalized bytes MUST be UTF-8 encoded JCS output.
3. All object member ordering, number serialization, string escaping, and whitespace handling MUST follow RFC 8785 rules exactly.
4. Implementations MUST pass conformance against published RFC 8785/JCS test vectors before being considered compliant.
5. Any canonicalization mismatch against RFC 8785 behavior MUST fail verification/signing.

## 4.2 Manifest Hash

`manifest_hash = sha256(canonical_manifest_bytes)`

- Stored as lowercase 64-hex string.
- Hash is not required to be embedded inside manifest body (to avoid self-reference loops).
- It MAY be carried externally via filename/ref metadata.

---

## 5. Manifest JSON Schema (Normative)

```json
{
  "schema_version": "1.0.0",
  "manifest": {
    "id": "optional human/build id",
    "created_at": "2026-05-13T12:34:56Z",
    "created_by": "pipeline-or-actor-id",
    "sequence": 42,
    "parent_manifest": {
      "algo": "sha256",
      "hash": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
    },
    "blobs": [
      {
        "path": "wiki/physics/relativity.md",
        "algo": "sha256",
        "hash": "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
        "size": 12345,
        "media_type": "text/markdown; charset=utf-8",
        "encoding": "identity"
      }
    ],
    "provenance": {
      "source_system": "headless-llm-wiki-builder",
      "source_repo": "https://example.org/wiki.git",
      "source_commit": "deadbeefcafebabe0123456789abcdef01234567",
      "build_id": "ci-20260513-001",
      "build_url": "https://ci.example.org/runs/123",
      "generator_version": "wiki-builder/2.3.1",
      "parameters": {
        "profile": "prod",
        "llm_model": "example-model-2026-04"
      }
    }
  }
}
```

## 5.1 Field Semantics

- `schema_version` (string, REQUIRED)
  - Semantic version of this manifest schema.
- `manifest` (object, REQUIRED)

Inside `manifest`:

- `id` (string, OPTIONAL)
  - Human-meaningful identifier; not authoritative.
- `created_at` (RFC3339 UTC string, REQUIRED)
- `created_by` (string, REQUIRED)
- `sequence` (integer >= 0, REQUIRED)
  - Monotonic per chain.
- `parent_manifest` (object|null, REQUIRED)
  - `null` for genesis.
  - Else:
    - `algo`: currently MUST be `"sha256"`
    - `hash`: 64-hex digest of canonical parent manifest bytes.
- `blobs` (array, REQUIRED; MAY be empty)
  - Full set of published blobs for this state (snapshot model), unless system explicitly adopts delta mode. This spec assumes snapshot mode for simpler verification.
- `provenance` (object, REQUIRED)
  - Build/source attestation metadata.

Blob entry fields:

- `path` (string, REQUIRED)
  - Logical path in published namespace; MUST be unique within `blobs`.
- `algo` (string, REQUIRED)
  - MUST be `"sha256"` in v1.
- `hash` (string, REQUIRED)
  - 64-hex digest of blob bytes.
- `size` (integer >= 0, REQUIRED)
- `media_type` (string, OPTIONAL)
- `encoding` (string, OPTIONAL, default `"identity"`)

---

## 6. JSON Schema Example (Machine-Readable Draft)

```json
{
  "$id": "https://example.org/schemas/headless-llm-wiki-manifest-1.0.0.json",
  "$schema": "https://json-schema.org/draft/2020-12/schema",
  "type": "object",
  "required": ["schema_version", "manifest"],
  "properties": {
    "schema_version": { "type": "string", "const": "1.0.0" },
    "manifest": {
      "type": "object",
      "required": [
        "created_at",
        "created_by",
        "sequence",
        "parent_manifest",
        "blobs",
        "provenance"
      ],
      "properties": {
        "id": { "type": "string" },
        "created_at": { "type": "string", "format": "date-time" },
        "created_by": { "type": "string", "minLength": 1 },
        "sequence": { "type": "integer", "minimum": 0 },
        "parent_manifest": {
          "oneOf": [
            { "type": "null" },
            {
              "type": "object",
              "required": ["algo", "hash"],
              "properties": {
                "algo": { "type": "string", "const": "sha256" },
                "hash": {
                  "type": "string",
                  "pattern": "^[a-f0-9]{64}$"
                }
              },
              "additionalProperties": false
            }
          ]
        },
        "blobs": {
          "type": "array",
          "items": {
            "type": "object",
            "required": ["path", "algo", "hash", "size"],
            "properties": {
              "path": { "type": "string", "minLength": 1 },
              "algo": { "type": "string", "const": "sha256" },
              "hash": {
                "type": "string",
                "pattern": "^[a-f0-9]{64}$"
              },
              "size": { "type": "integer", "minimum": 0 },
              "media_type": { "type": "string" },
              "encoding": { "type": "string" }
            },
            "additionalProperties": false
          }
        },
        "provenance": {
          "type": "object",
          "required": [
            "source_system",
            "source_repo",
            "source_commit",
            "build_id",
            "generator_version"
          ],
          "properties": {
            "source_system": { "type": "string" },
            "source_repo": { "type": "string" },
            "source_commit": { "type": "string", "minLength": 7 },
            "build_id": { "type": "string" },
            "build_url": { "type": "string" },
            "generator_version": { "type": "string" },
            "parameters": { "type": "object" }
          },
          "additionalProperties": true
        }
      },
      "additionalProperties": false
    }
  },
  "additionalProperties": false
}
```

---

## 7. Detached Signature (`manifest.json.sig`)

## 7.1 What Is Signed

Sign exactly the canonical bytes of `manifest.json`:

`payload = canonicalize_json(manifest.json)`

## 7.2 Signature File Format

Recommended structure:

```json
{
  "sig_version": "1.0.0",
  "manifest_hash": {
    "algo": "sha256",
    "hash": "cccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccc"
  },
  "signatures": [
    {
      "key_id": "ed25519-prod-2026q2",
      "algorithm": "ed25519",
      "signature": "base64-raw-signature-bytes"
    }
  ]
}
```

Rules:
- `manifest_hash.hash` MUST equal SHA-256 of canonical manifest bytes.
- `signatures` MUST be a non-empty array of signature objects.
- Every signature object's `key_id` MUST map to trusted public key material in verifier trust store.
- **Multi-Actor Conflict Policy (MUST):**
  - Verification MUST fail if any signature in `signatures` is invalid or signed by a revoked `key_id`.
  - The set of valid `key_id` values MUST be hard-coded in the verifier profile.
- Detached file name MUST be `manifest.json.sig`.

## 7.3 Mandatory Crypto Policy (Production v1)

- For production (`v1`), Ed25519 is the ONLY allowed signature algorithm.
- For production (`v1`), the verifier MUST reject all non-Ed25519 algorithms with zero exceptions.
- Private signing keys MUST remain offline or in HSM/KMS.

---

## 8. Merkle-Tree Chaining Semantics

## 8.1 Chain as Commit-Merkle

Each manifest digest commits to:

1. All manifest metadata,
2. Entire blob listing (paths + hashes + sizes + metadata),
3. Parent pointer digest.

Therefore, changing any blob or metadata changes manifest hash; changing history changes descendant hashes.

## 8.2 Effective Root of Trust

- The Root of Trust is the combination of (1) Pinned Genesis Hash and (2) Hard-coded Permitted Ed25519 Key IDs. No other signature policy or agility is permitted.
- Verifier MUST validate each manifest signature and hash linkage.
- For production, pinned genesis is the MANDATORY root of trust.
- The final crawled genesis hash MUST match configured pin.

## 8.3 Snapshot Integrity

Because `blobs` is snapshot-state, a manifest hash is a complete commitment to full published content set at that sequence.

---

## 9. Atomic Deploy Procedure

Goal: never expose partial state.

## 9.1 Build/Staging

1. Write blobs to `objects/sha256/<hash>.tmp`.
2. `fsync(file)`.
3. `rename(tmp -> final-hash-path)` (atomic on same filesystem).
4. `fsync(objects/sha256 directory)`.

Repeat for all blobs.

5. Generate `manifest.json`.
6. Canonicalize and compute `manifest_hash`.
7. Produce `manifest.json.sig`.
8. Write both into staging manifest dir:
   - `manifests/<manifest-id>.tmp/manifest.json`
   - `manifests/<manifest-id>.tmp/manifest.json.sig`
9. `fsync(files)` + `fsync(dir)`.
10. `rename(manifests/<id>.tmp -> manifests/<id>)`.
11. `fsync(manifests dir)`.

## 9.2 Publish Switch

- Update `refs/current` atomically:
  - symlink swap via temp link + rename, or
  - atomic file replace containing manifest-id/hash.
- Keep `refs/previous` for rollback (optional).

Sequence:

1. Read old `refs/current` -> write `refs/previous` (optional).
2. Create `refs/current.new` pointing to new manifest.
3. `rename(refs/current.new -> refs/current)`.
4. `fsync(refs dir)`.

No client should observe mixed old/new content since objects are immutable and ref swap is atomic.

---

## 10. Verification Algorithm (Normative Pseudocode)

## 10.1 Verify Current Manifest and Full Chain

```text
function verify_current(root):
    current_ref = read_ref(root + "/refs/current")
    mpath = root + "/manifests/" + current_ref + "/manifest.json"
    spath = root + "/manifests/" + current_ref + "/manifest.json.sig"

    manifest = parse_json(read_bytes(mpath))
    sigdoc = parse_json(read_bytes(spath))

    verify_manifest_document(manifest)
    cbytes = canonicalize_json(manifest)
    mh = sha256_hex(cbytes)

    assert sigdoc.manifest_hash.algo == "sha256"
    assert sigdoc.manifest_hash.hash == mh
    verify_detached_signature(sigdoc, cbytes, trusted_keys)

    verify_blob_set(root, manifest.manifest.blobs)

    chain = []
    chain.append(mh)

    parent = manifest.manifest.parent_manifest
    seq = manifest.manifest.sequence

    while parent != null:
        assert parent.algo == "sha256"

        p = load_manifest_by_hash(root, parent.hash) 
        # implementation mapping can be hash->manifest-id index or linear scan

        verify_manifest_document(p.manifest_json)
        pcbytes = canonicalize_json(p.manifest_json)
        pmh = sha256_hex(pcbytes)
        assert pmh == parent.hash

        psig = p.sig_json
        assert psig.manifest_hash.hash == pmh
        verify_detached_signature(psig, pcbytes, trusted_keys)

        assert p.manifest_json.manifest.sequence < seq
        seq = p.manifest_json.manifest.sequence

        verify_blob_set(root, p.manifest_json.manifest.blobs)

        chain.append(pmh)
        parent = p.manifest_json.manifest.parent_manifest

    # now at genesis
    assert parent == null
    verify_genesis_policy(chain[-1])
    return { "ok": true, "head": chain[0], "genesis": chain[-1], "depth": len(chain) }
```

For production (`v1`), `verify_genesis_policy(chain[-1])` is MANDATORY and MUST fail verification if the final crawled genesis hash does not match the configured pin.

## 10.2 Blob Verification

```text
function verify_blob_set(root, blobs):
    seen_paths = set()
    for b in blobs:
        assert b.algo == "sha256"
        assert b.path not in seen_paths
        seen_paths.add(b.path)

        opath = root + "/objects/sha256/" + b.hash
        bytes = read_bytes(opath)
        assert len(bytes) == b.size
        assert sha256_hex(bytes) == b.hash
```

## 10.3 Detached Signature Verification

```text
function verify_detached_signature(sigdoc, payload_bytes, trusted_keys):
    assert len(sigdoc.signatures) > 0

    valid_count = 0
    for s in sigdoc.signatures:
        key = trusted_keys[s.key_id]
        assert key != null
        assert s.algorithm == key.algorithm
        sig = base64_decode(s.signature)
        ok = crypto_verify(s.algorithm, key.public, payload_bytes, sig)

        # Zero-Trust policy: any invalid/revoked signature fails; only hard-coded key_id set is permitted
        assert ok == true
        assert is_hard_coded_permitted_key_id(s.key_id) == true
        valid_count += 1

    assert valid_count > 0
```

---

## 11. Genesis Crawl and Trust Policy

## 11.1 Crawl-Back Behavior

Verifier MUST:

1. Start from `refs/current`.
2. Validate current manifest hash + signature.
3. Follow `parent_manifest.hash` repeatedly.
4. At each hop validate:
   - canonical hash match,
   - signature authenticity,
   - schema validity,
   - sequence monotonic decrease,
   - blob integrity (full or policy-based partial).
5. Stop when `parent_manifest == null` (genesis).

## 11.2 Genesis Trust Modes

- Pinned Genesis is the EXCLUSIVE trust mode. No other modes are permitted.

## 11.3 Signing Key Rotation and Revocation Policy

Production verifiers and signing pipelines MUST enforce all of the following:

1. Key rotation is forbidden within a stable chain.
2. Any key change REQUIRES a new chain with a new pinned genesis.
3. Stable chains MUST use the permanent `key_id` values established at genesis.
4. Revoked `key_id` values MUST be rejected immediately, even if signatures are otherwise valid.
5. Verification MUST fail closed if revocation status cannot be determined from trusted local configuration.

---

## 12. Failure Conditions

Verification MUST fail on any of:

- Missing object file.
- Blob hash mismatch.
- Blob size mismatch.
- Duplicate blob path in a manifest.
- Invalid schema version or malformed manifest.
- Non-canonical signature payload assumptions.
- Manifest hash mismatch.
- Signature mismatch or unknown `key_id`.
- Parent hash mismatch.
- Sequence not strictly decreasing during crawl-back.
- Genesis pin mismatch (if policy enabled).

---

## 13. Example Manifests

## 13.1 Genesis Manifest (`sequence=0`)

```json
{
  "schema_version": "1.0.0",
  "manifest": {
    "id": "genesis-2026-05-13",
    "created_at": "2026-05-13T00:00:00Z",
    "created_by": "bootstrap-pipeline",
    "sequence": 0,
    "parent_manifest": null,
    "blobs": [
      {
        "path": "wiki/index.md",
        "algo": "sha256",
        "hash": "0f4c6f6a2a1f4d9f3d8a7d3cf5f3efcb8ec98d2f9ce6d112233445566778899a",
        "size": 2048,
        "media_type": "text/markdown; charset=utf-8",
        "encoding": "identity"
      }
    ],
    "provenance": {
      "source_system": "headless-llm-wiki-builder",
      "source_repo": "https://example.org/wiki.git",
      "source_commit": "1111111111111111111111111111111111111111",
      "build_id": "bootstrap-0001",
      "build_url": "https://ci.example.org/runs/bootstrap-0001",
      "generator_version": "wiki-builder/1.0.0",
      "parameters": {
        "profile": "prod"
      }
    }
  }
}
```

## 13.2 Child Manifest (`sequence=1`)

```json
{
  "schema_version": "1.0.0",
  "manifest": {
    "id": "release-2026-05-14",
    "created_at": "2026-05-14T00:05:00Z",
    "created_by": "ci-prod",
    "sequence": 1,
    "parent_manifest": {
      "algo": "sha256",
      "hash": "9f0d7a6d6f1a04f2a33e8f70c5d74f89b2f6f5d4f6570cb7c4a8e2bc1234abcd"
    },
    "blobs": [
      {
        "path": "wiki/index.md",
        "algo": "sha256",
        "hash": "2d6e88fe12d5b0a4b5f1f1109ac93743dc35daeb8b4344c6ca1234567890abcd",
        "size": 2230,
        "media_type": "text/markdown; charset=utf-8",
        "encoding": "identity"
      },
      {
        "path": "wiki/ai/agents.md",
        "algo": "sha256",
        "hash": "3f3f3f3f3f3f3f3f3f3f3f3f3f3f3f3f3f3f3f3f3f3f3f3f3f3f3f3f3f3f3f3f",
        "size": 8192,
        "media_type": "text/markdown; charset=utf-8",
        "encoding": "identity"
      }
    ],
    "provenance": {
      "source_system": "headless-llm-wiki-builder",
      "source_repo": "https://example.org/wiki.git",
      "source_commit": "2222222222222222222222222222222222222222",
      "build_id": "ci-20260514-0001",
      "build_url": "https://ci.example.org/runs/987654",
      "generator_version": "wiki-builder/2.3.1",
      "parameters": {
        "profile": "prod",
        "temperature": 0.0
      }
    }
  }
}
```

---

## 14. Operational Recommendations

- Keep object store append-only; never mutate existing hash paths.
- Store an index `manifest_hash -> manifest location` to speed parent resolution.
- Periodically run full-chain audits offline.
- Replicate `objects/` and `manifests/` before ref switch in multi-node deploys.
- Emit verification receipts (head hash, genesis hash, chain depth, key IDs).

---

## 15. Security Considerations

- SHA-256 chosen for broad interoperability; future agility should be handled by schema version upgrade.
- Detached signatures prevent silent manifest tampering.
- Hash chaining prevents history rewrite unless attacker can forge signatures or replace trust anchors.
- Atomic ref swap prevents torn reads during deployment.
- Trust store protection is critical; compromise of trusted private key invalidates authenticity guarantees.

---

## 16. Minimal End-to-End Publish Flow (Summary)

```text
1. Hash each blob -> write to objects/sha256/<hash> atomically.
2. Build manifest snapshot with parent_manifest hash.
3. Canonicalize manifest.json and compute manifest_hash.
4. Sign canonical bytes -> manifest.json.sig.
5. Atomically publish manifest directory.
6. Atomically update refs/current to new manifest.
7. Verifiers validate head, blobs, signatures, and parent chain back to genesis.
```

---

## 17. Compatibility and Evolution

- Backward-incompatible changes MUST bump major `schema_version`.
- New optional fields MAY be added without major bump.
- Verifiers SHOULD ignore unknown optional fields unless policy forbids.
- Signature document version (`sig_version`) evolves independently from manifest schema.

### 17.1 MANDATORY Operational Resilience

1. All signing keys MUST be generated, stored, and used exclusively within FIPS 140-2 Level 3 (or higher) HSMs.
2. All signing operations MUST enforce M-of-N human-in-the-loop governance approval before signature issuance.
3. Operators MUST maintain a documented Disaster Recovery (DR) plan for deterministic chain recreation from trusted backups and anchors.
4. The DR plan MUST be tested at least annually and after major control-plane or key-management changes.
5. Verifiers and release governance controls MUST treat any signing flow that does not meet these requirements as non-conformant.

---

## 18. Conformance Checklist

An implementation is conformant if it:

1. Stores blobs at `objects/sha256/<hash>` with SHA-256 immutability.
2. Produces canonical manifest JSON according to this spec.
3. Includes required manifest fields and valid `parent_manifest` semantics.
4. Generates detached `manifest.json.sig` over canonical bytes.
5. Performs atomic publish and atomic pointer switch.
6. Verifies chain and signatures from head to genesis with defined failure behavior.

### 18.1 MANDATORY Supply Chain Compliance

1. All artifacts, including blobs and manifests, MUST satisfy SLSA Level 4 provenance and build requirements.
2. Provenance validation MUST cover the full dependency and generation chain for each published artifact.
3. Verifiers MUST fail closed if any part of the provenance chain is missing, unverifiable, or not compliant with SLSA Level 4.
4. Any release that cannot prove end-to-end SLSA Level 4 compliance MUST be rejected as non-conformant.

---

## 19. Incident Response & Continuous Compliance

1. Implementations MUST maintain real-time detection for chain forks, parent-link divergence, or unauthorized Key ID usage.
2. Monitoring and alerting controls MUST be active continuously for production signing and verification paths.
3. Incident response SLA for cryptographic revocation and isolation MUST be less than 1 hour from detection.
4. Revocation/isolation actions MUST be documented, auditable, and linked to impacted manifest and key identifiers.
5. Any inability to meet this SLA MUST be treated as a critical compliance failure and block further publication.

---

## 21. Certifiable Regime Compliance

All implementations claiming **Absolute Highest Industrial-Grade** status MUST comply fully with `05_assurance_and_governance_regime.md`.

1. Compliance with Specifications 01-04 alone is insufficient for this status.
2. Implementations MUST provide closed, signed, and machine-verifiable governance evidence per Specification 05.
3. Any non-conformance against Specification 05 MUST disqualify the implementation from being considered **Absolute Highest Industrial-Grade**.
