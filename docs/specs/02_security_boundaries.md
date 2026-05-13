# Security Boundaries Specification for Ingestion Pipeline
**Status:** Final / Stable  
**Version:** 1.0.0  
**Audience:** Storage, indexing, deployment, and verification implementers  
**Normative Language:** The key words MUST, MUST NOT, SHOULD, MAY are to be interpreted as in RFC 2119.

---

## 1. Scope

This specification defines security controls for the ingestion path from untrusted external content to the `/raw` persistence layer, including:

1. Trust boundaries and required control points.
2. Allowlist policy for source domains, MIME-types, and maximum file sizes.
3. Containerized parser sandbox requirements to prevent privilege escalation and filesystem mutation.
4. A risk register mapping threats to technical mitigations.

---

## 2. Trust Boundaries

## 2.1 Pipeline Stages

The ingestion pipeline is treated as the following sequence:

1. `External Source` (internet, third-party APIs, uploaded artifacts, feeds)
2. `Fetcher` (HTTP client + transport validation)
3. `Quarantine Buffer` (temporary, non-executable staging)
4. `Parser Sandbox` (format-specific normalization/extraction)
5. `Validation Gate` (schema, MIME, size, hash, policy checks)
6. `/raw` Layer (immutable raw object storage)

## 2.2 Boundary Definitions

1. **Boundary A: External Source -> Fetcher**
- Trust level shift: `Untrusted` -> `Conditionally admitted bytes`.
- Required controls:
  - TLS verification with hostname validation.
  - DNS resolution using trusted resolvers only.
  - Domain allowlist enforcement before request dispatch.
  - Redirect policy: max 3 redirects, each re-validated against allowlist.

2. **Boundary B: Fetcher -> Quarantine Buffer**
- Trust level shift: `Remote bytes` -> `Locally staged untrusted artifact`.
- Required controls:
  - Enforce transfer size cap during streaming (abort on overflow).
  - Store as opaque bytes only; no auto-decompression or auto-execution.
  - Record provenance metadata (source URL, timestamp, digest, content-type header).

3. **Boundary C: Quarantine Buffer -> Parser Sandbox**
- Trust level shift: `Untrusted bytes` -> `Parsed intermediate`.
- Required controls:
  - Parser runs in isolated container with read-only root filesystem.
  - Input mounted read-only.
  - No network egress from parser runtime.
  - Strict CPU, memory, PID, and execution time limits.

4. **Boundary D: Parser Sandbox -> Validation Gate**
- Trust level shift: `Untrusted parse output` -> `Policy-evaluated candidate`.
- Required controls:
  - MIME sniffing and magic-byte verification against allowlist.
  - Canonicalization and schema validation.
  - Reject parser outputs that exceed normalized size limits.
  - Recompute digest for accepted normalized artifact.

5. **Boundary E: Validation Gate -> /raw**
- Trust level shift: `Validated artifact` -> `Persisted trusted-by-policy data`.
- Required controls:
  - Write-once semantics for content-addressed objects.
  - Path safety checks (`..`, absolute paths, symlink traversal disallowed).
  - Atomic write + fsync + immutable permission model after write.

---

## 3. Allowlist Policy

## 3.1 Domain Allowlist

Only domains explicitly configured in policy MAY be fetched. Wildcard domains MUST NOT be used. All fetched domains MUST be fully qualified and explicitly listed in the hard-coded allowlist.

Example baseline allowlist:

- `en.wikipedia.org`
- `www.wikimedia.org`
- `arxiv.org`
- `export.arxiv.org`
- `docs.python.org`
- `developer.mozilla.org`
- `www.rfc-editor.org`

Domain enforcement rules:

1. Canonicalize host to lower-case and IDNA/punycode before matching.
2. Resolve and verify final redirect host against allowlist.
3. Block direct IP-literal URLs unless explicitly allowlisted.
4. Block private, loopback, link-local, and RFC1918 destinations (SSRF protection).

## 3.2 MIME-Type Allowlist

Allowed content-types (exact media type, ignoring parameters):

- `text/plain`
- `text/markdown`
- `text/html`
- `application/pdf`
- `application/json`
- `application/xml`
- `text/xml`
- `application/rss+xml`
- `application/atom+xml`
- `text/csv`

MIME enforcement rules:

1. Declared `Content-Type` header MUST match allowlist.
2. Sniffed/magic MIME MUST also match allowlist.
3. If declared and sniffed MIME disagree, reject by default.
4. Compressed archives (`application/zip`, tar variants, 7z, rar) MUST be denied unless explicitly enabled with separate decompression controls.
5. Executables and script-bearing binaries MUST be denied (`application/x-executable`, `application/x-sharedlib`, `application/java-archive`, etc.).

## 3.3 Maximum File Sizes

Size limits are enforced during download and after normalization.

| MIME-type | Max inbound size | Max normalized size |
|---|---:|---:|
| `text/plain` | 5 MiB | 5 MiB |
| `text/markdown` | 10 MiB | 10 MiB |
| `text/html` | 15 MiB | 8 MiB |
| `application/pdf` | 25 MiB | 15 MiB extracted text |
| `application/json` | 5 MiB | 5 MiB |
| `application/xml` / `text/xml` | 5 MiB | 5 MiB |
| `application/rss+xml` / `application/atom+xml` | 5 MiB | 5 MiB |
| `text/csv` | 20 MiB | 20 MiB |

Global constraints:

1. Any single object > `25 MiB` MUST be rejected.
2. Decompression/expansion ratio MUST be capped at `20:1`.
3. Parser execution MUST halt on limit breach and emit structured policy error.

---

## 4. Parser Sandbox Profile (Containerized)

## 4.1 Runtime Isolation Requirements

Parser containers MUST run with:

1. `no-new-privileges:true`
2. Non-root user (`uid != 0`, `gid != 0`)
3. Read-only root filesystem
4. Dedicated writable scratch tmpfs only (`/tmp`, size-capped)
5. Input mount read-only (`/in`)
6. Output mount write-only or append-only interface (`/out`)
7. Network disabled (`--network=none` or equivalent)
8. Linux capabilities dropped (`ALL`), with no add-back by default
9. `seccomp` profile MUST enforce the following syscall allowlist exactly: `read`, `write`, `openat`, `close`, `fstat`, `lseek`, `mmap`, `mprotect`, `munmap`, `brk`, `rt_sigaction`, `rt_sigprocmask`, `rt_sigreturn`, `exit_group`, `getrandom`, `futex`, `readlinkat`, `getdents64`. All other syscalls MUST be blocked.
10. AppArmor/SELinux profile enforcing filesystem and syscall restrictions
11. Parser container images MUST be signed and signature-verified before execution
12. Parser runtime images MUST be digest-pinned (no mutable tags in production)
13. Parser images MUST pass SBOM generation and vulnerability scanning gates before release

### 4.1.1 Parser Image Signature Key ID Policy (MUST)

1. Verification MUST enforce a hard-coded set of permitted `key_id` values.
2. Wildcards, issuer constraints, and SAN/subject constraints MUST NOT be used for policy decisions.
3. Verification MUST require valid cryptographic signatures and MUST fail closed on missing signatures, invalid signatures, unknown roots, revoked `key_id` values, or policy mismatch.
4. Verification events MUST be auditable: verifier logs MUST record signer `key_id`, attestation subject digest, verification timestamp, and specific reject reason on failure.

## 4.2 Resource and Execution Limits

1. Memory limit: `512 MiB` hard cap.
2. CPU limit: `1` vCPU equivalent (`1000m`) per parse task.
3. PID limit: `128`.
4. Wall-clock timeout: `30s` per artifact.
5. File descriptor limit: `1024`.
6. Maximum child process depth: `1`.

## 4.3 Filesystem Mutation Controls

1. Parser MUST NOT mount host paths other than explicit `/in` and `/out` bind points.
2. `/in` MUST be read-only and immutable during run.
3. `/out` MUST be scoped to per-task directory and cleaned after collection.
4. Symlink creation in output MUST be rejected at validation gate.
5. Hard links, device nodes, and special files in output MUST be rejected.

## 4.4 Example OCI Security Configuration

```yaml
securityContext:
  runAsNonRoot: true
  runAsUser: 10001
  runAsGroup: 10001
  allowPrivilegeEscalation: false
  readOnlyRootFilesystem: true
  capabilities:
    drop: ["ALL"]
  seccompProfile:
    type: Local

resources:
  limits:
    cpu: "1"
    memory: "512Mi"

container:
  args: ["--input=/in/artifact", "--output=/out/result.json"]
  volumeMounts:
    - name: in
      mountPath: /in
      readOnly: true
    - name: out
      mountPath: /out
      readOnly: false
    - name: tmp
      mountPath: /tmp

volumes:
  - name: in
    persistentVolumeClaim:
      claimName: ingestion-quarantine-ro
  - name: out
    emptyDir:
      sizeLimit: 32Mi
  - name: tmp
    emptyDir:
      medium: Memory
      sizeLimit: 64Mi
```

The local profile MUST be the strict allowlist defined in Section 4.1.

---

## 5. Risk Register and Technical Mitigations

| Risk | Attack Path | Impact | Required Mitigations |
|---|---|---|---|
| SSRF to internal services | Malicious URL or redirect to private IP ranges | Credential theft, internal reconnaissance | Domain allowlist, redirect re-validation, IP range denylist (RFC1918/loopback/link-local), DNS pinning per request |
| Parser RCE via malformed file | Exploit in PDF/HTML/XML parser | Host compromise or lateral movement | Container isolation, non-root, no-new-privileges, dropped capabilities, seccomp/AppArmor, runtime patching cadence |
| Filesystem mutation outside allowed output | Parser writes to host-mounted paths or escapes via symlinks | Data corruption, tampering | Read-only rootfs, minimal mounts, `/in` RO, symlink/hardlink/device-file rejection, output path canonicalization |
| Decompression bomb / parser resource exhaustion | Highly compressible or deeply nested content | DoS, queue starvation | Inbound size cap, expansion ratio cap, CPU/memory/time/PID limits, bounded retry strategy |
| MIME confusion / content smuggling | Header says safe type, payload is executable/active | Execution in downstream systems | Dual MIME verification (header + magic), mismatch reject policy, deny executable/archive types by default |
| Malicious active HTML/script content | Embedded scripts, iframes, remote refs in HTML | XSS in downstream renderers | Sanitization/canonicalization in parser, strip active content, treat `/raw` as data-only, downstream CSP |
| Supply-chain compromise in parser image | Vulnerable or tampered parser container | Persistent compromise risk | Signed images, digest-pinned deployments, SBOM + CVE scanning gate, minimal base image |
| TOCTOU between validation and persist | Artifact altered after validation before write | Integrity bypass | Content-addressed hashing at admission and pre-write, atomic write+fsync, immutable object store semantics |
| Log injection / control-char abuse | Crafted metadata or filenames in logs | Alert evasion, forensic degradation | Structured JSON logging, control-character escaping, normalized source metadata fields |
| Excessive parser output | Parser emits oversized normalized data | Storage abuse, downstream failures | Normalized size caps per MIME, output schema validation, reject on cap breach |

---

## 6. Minimum Enforcement Checklist

1. Enforce domain allowlist at request start and after each redirect.
2. Enforce MIME allowlist using both header and sniffed content.
3. Enforce hard byte limits during stream and post-parse normalization.
4. Run all parsers in locked-down, no-network, non-root containers.
5. Reject any parser output containing symlinks, devices, or path traversal.
6. Persist to `/raw` only after validation gate success and digest verification.
7. Emit auditable structured events for every reject decision.
