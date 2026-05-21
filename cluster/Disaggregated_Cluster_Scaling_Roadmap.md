# Disaggregated Cluster Scaling Roadmap

> **Goal**: Scale a 5090 prefill + MI50 decode disaggregated inference cluster in incremental phases,  
> validating each step before adding hardware.

---

## Architecture Overview

```
PREFILL NODE (fixed across all phases)
  Board:  ASRock Rack GNRD8-2L2T (Xeon 6, 7× PCIe 5.0 x16)
  CPU:    Intel Xeon 6 6521P ES (R1S, 136 PCIe 5.0 lanes)
  GPU:    RTX 5090 (Slot 1, PCIe 5.0 x16 = 63 GB/s)
  NIC:    MCX516A-CDAT #1 (Slot 2, PCIe 5.0 x16 = 32 GB/s)
  Role:   kv_producer — processes all prompt tokens, sends KV cache to decode nodes

DECODE CLUSTER (scales across phases)
  Board A: JGINYUE EPYC-H13 (single SP3, 4× PCIe 4.0 x16 + 1× PCIe 4.0 x8)
  Board B: JGINYUE EPYC-H13 (added in Phase 3)
  CPU:     EPYC 7302P ES per board (~$50-100)
  NIC:     MCX516A-CDAT in Slot 5 (PCIe 4.0 x8 = 16 GB/s host BW)
  Role:    kv_consumer — receives KV cache, runs decode-only vLLM
```

---

## Phase 1 — Minimal Viable Cluster
### Hardware

```
PREFILL NODE                         DECODE NODE A (EPYC-H13 #1)
(GNRD8-2L2T)                         
┌─────────────────────┐             ┌──────────────────────────┐
│ Slot 1: RTX 5090    │             │ Slot 1: MI50 32GB  #1    │
│ Slot 2: CX5 Ex #1   │             │ Slot 2: MI50 32GB  #2    │
│  Port 0 ────DAC #1──┼─────────────► CX5 Ex Port 0            │
│  Port 1 ────DAC #2──┼─────────────► CX5 Ex Port 1            │
└─────────────────────┘             │ Slot 5 (x8): CX5 Ex      │
                                    └──────────────────────────┘
```

### Specs
| Metric | Value |
|---|---|
| Decode VRAM | 2× 32GB = **64GB** |
| Concurrent decode streams | **2** |
| Decode tok/s (Gemma 4 26B Q4) | ~120–160 tok/s total |
| KV transfer per MI50 | Dedicated 100G = **12.5 GB/s** ✅ |
| KV latency @32K ctx | ~250ms |
| 5090 utilization | ~14% (decode is the bottleneck) |
| Cables needed | 2× DAC QSFP28 |
| Switch needed | ❌ None |

### vLLM Config
```yaml
# Prefill node (GNRD8-2L2T)
kv_transfer_config:
  kv_connector: NixlConnector
  kv_role: kv_producer
  kv_ip: 0.0.0.0
  kv_port: 14579

# Decode node A — MI50 #1
kv_transfer_config:
  kv_connector: NixlConnector
  kv_role: kv_consumer
  kv_ip: 192.168.10.2   # CX5 Port 0 on EPYC-H13 #1
  kv_port: 14579

# Decode node A — MI50 #2
kv_transfer_config:
  kv_connector: NixlConnector
  kv_role: kv_consumer
  kv_ip: 192.168.11.2   # CX5 Port 1 on EPYC-H13 #1
  kv_port: 14579
```

### IP Assignment
```
GNRD8-2L2T  CX5 #1 Port 0: 192.168.10.1/30
EPYC-H13 #1 CX5    Port 0: 192.168.10.2/30   ← DAC #1

GNRD8-2L2T  CX5 #1 Port 1: 192.168.11.1/30
EPYC-H13 #1 CX5    Port 1: 192.168.11.2/30   ← DAC #2
```

### Validation Checklist
- [ ] `ibv_devinfo` shows CX5 Ex on both nodes
- [ ] `ping 192.168.10.2` and `192.168.11.2` from prefill node
- [ ] `ib_send_bw` shows >90 Gbps on each link
- [ ] vLLM prefill node starts with `kv_role: kv_producer`
- [ ] Both MI50 decode workers start with `kv_role: kv_consumer`
- [ ] Run 2 concurrent 32K context requests, measure TTFT < 500ms each

---

## Phase 2 — Expand Decode Node A to 4× MI50
### Hardware Change
Add MI50 #3 and #4 to EPYC-H13 #1 (Slots 3 and 4).

```
PREFILL NODE                         DECODE NODE A (EPYC-H13 #1) — EXPANDED
(GNRD8-2L2T)                         
┌─────────────────────┐             ┌──────────────────────────┐
│ Slot 1: RTX 5090    │             │ Slot 1: MI50 32GB  #1    │
│ Slot 2: CX5 Ex #1   │             │ Slot 2: MI50 32GB  #2    │
│  Port 0 ────DAC #1──┼─────────────► CX5 Ex Port 0  ┐         │
│  Port 1 ────DAC #2──┼─────────────► CX5 Ex Port 1  ┘         │
└─────────────────────┘             │ Slot 3: MI50 32GB  #3    │
                                    │ Slot 4: MI50 32GB  #4    │
                                    │ Slot 5 (x8): CX5 Ex      │
                                    └──────────────────────────┘
```

> ⚠️ **NIC constraint**: CX5 Ex has only 2 ports. MI50 #3 and #4 share the same
> 2 links as MI50 #1 and #2. The router assigns each request to one MI50 —
> two MI50s on the same port contend for 12.5 GB/s (6.25 GB/s each simultaneously).
> At low concurrency this is rarely an issue.

### Specs
| Metric | Value |
|---|---|
| Decode VRAM | 4× 32GB = **128GB** |
| Concurrent decode streams | **4** |
| Decode tok/s total | ~240–320 tok/s |
| KV transfer per MI50 | Shared 100G = **6.25 GB/s** worst case |
| KV latency @32K ctx | 250ms (uncontended) → 496ms (both ports busy) |
| 5090 utilization | ~29% |
| New cables needed | ❌ None (reuse Phase 1 cables) |
| Switch needed | ❌ None |

### vLLM Config Addition
```yaml
# Add two new decode workers for MI50 #3 and #4
# They share CX5 IPs with MI50 #1 and #2 — vLLM router
# handles request assignment per worker process

# Decode node A — MI50 #3 (same Port 0 IP, different worker port)
kv_transfer_config:
  kv_connector: NixlConnector
  kv_role: kv_consumer
  kv_ip: 192.168.10.2
  kv_port: 14580   # different port from MI50 #1

# Decode node A — MI50 #4 (same Port 1 IP, different worker port)
kv_transfer_config:
  kv_connector: NixlConnector
  kv_role: kv_consumer
  kv_ip: 192.168.11.2
  kv_port: 14580
```

### Validation Checklist
- [ ] All 4 MI50s visible via `rocm-smi`
- [ ] 4 vLLM consumer workers running independently
- [ ] 4 concurrent 32K requests complete without OOM
- [ ] Monitor `ib_send_bw` — confirm no port drops below 6 Gbps under load
- [ ] Confirm MI50 VRAM headroom: Q4_K_M model (~15.5GB) + KV Q8_0 leaves >14GB

---

## Phase 3 — Add Decode Node B (EPYC-H13 #2 + 2× MI50)
### Hardware Change
Add second EPYC-H13 board with 2× MI50. Add MCX516A-CDAT #2 to prefill node.

```
PREFILL NODE                    DECODE NODE A           DECODE NODE B
(GNRD8-2L2T)                   (EPYC-H13 #1)            (EPYC-H13 #2)
┌──────────────────┐           ┌──────────────┐         ┌──────────────┐
│ Slot 1: RTX 5090 │           │ Slot 1: MI50 #1│        │ Slot 1: MI50 #5│
│ Slot 2: CX5 Ex#1 │           │ Slot 2: MI50 #2│        │ Slot 2: MI50 #6│
│  Port 0 ──DAC #1─┼───────────► CX5 Port 0    │        │ Slot 5: CX5 Ex │
│  Port 1 ──DAC #2─┼───────────► CX5 Port 1    │        └──────┬─────────┘
│ Slot 3: CX5 Ex#2 │           │ Slot 3: MI50 #3│               │
│  Port 0 ──DAC #3─┼───────────────────────────────────────────► Port 0
│  Port 1 ──DAC #4─┼───────────────────────────────────────────► Port 1
└──────────────────┘           │ Slot 4: MI50 #4│
                               │ Slot 5: CX5 Ex │
                               └──────────────┘
```

### Specs
| Metric | Value |
|---|---|
| Decode VRAM | 6× 32GB = **192GB** |
| Concurrent decode streams | **6** |
| Decode tok/s total | ~360–480 tok/s |
| KV transfer (Node A) | Shared across 4 MI50s on 2 ports |
| KV transfer (Node B) | Dedicated 100G per port → 2 MI50s |
| 5090 utilization | ~43% |
| New hardware | CX5 Ex #2 (~$150 used) + 2× DAC cables + EPYC-H13 #2 + 2× MI50 |
| Switch needed | ❌ None |

### IP Assignment
```
GNRD8-2L2T  CX5 #1 Port 0: 192.168.10.1 → EPYC-H13 #1 Port 0: 192.168.10.2
GNRD8-2L2T  CX5 #1 Port 1: 192.168.11.1 → EPYC-H13 #1 Port 1: 192.168.11.2
GNRD8-2L2T  CX5 #2 Port 0: 192.168.12.1 → EPYC-H13 #2 Port 0: 192.168.12.2
GNRD8-2L2T  CX5 #2 Port 1: 192.168.13.1 → EPYC-H13 #2 Port 1: 192.168.13.2
```

### Validation Checklist
- [ ] `ibv_devinfo` shows 2× CX5 Ex on prefill node
- [ ] All 4 DAC links show >90 Gbps via `ib_send_bw`
- [ ] 6 concurrent decode workers running across 2 boards
- [ ] TTFT stable under 6-user concurrent load

---

## Phase 4 — Full Cluster: 8× MI50 32GB
### Hardware Change
Add MI50 #7 and #8 to EPYC-H13 #2 (Slots 3 and 4).

```
PREFILL NODE                    DECODE NODE A           DECODE NODE B
(GNRD8-2L2T)                   (EPYC-H13 #1)            (EPYC-H13 #2)
┌──────────────────┐           ┌──────────────┐         ┌──────────────┐
│ Slot 1: RTX 5090 │           │ Slot 1: MI50 #1│        │ Slot 1: MI50 #5│
│ Slot 2: CX5 Ex#1 │           │ Slot 2: MI50 #2│        │ Slot 2: MI50 #6│
│  Port 0 ──DAC #1─┼───────────► CX5 Port 0    │        │ Slot 3: MI50 #7│
│  Port 1 ──DAC #2─┼───────────► CX5 Port 1    │        │ Slot 4: MI50 #8│
│ Slot 3: CX5 Ex#2 │           │ Slot 3: MI50 #3│        │ Slot 5: CX5 Ex │
│  Port 0 ──DAC #3─┼───────────────────────────────────► Port 0           │
│  Port 1 ──DAC #4─┼───────────────────────────────────► Port 1           │
└──────────────────┘           │ Slot 4: MI50 #4│        └──────────────┘
                               │ Slot 5: CX5 Ex │
                               └──────────────┘
```

### Final Cluster Specs
| Metric | Value |
|---|---|
| Total Decode VRAM | 8× 32GB = **256GB** |
| Concurrent decode streams | **8** |
| Total decode tok/s | ~480–640 tok/s |
| 5090 prefill utilization | ~57% |
| KV links | 4× dedicated 100G (one per 2 MI50s) |
| KV latency @32K ctx | 250ms (uncontended) |
| Switch needed | ❌ None |
| Total DAC cables | 4 |
| Total CX5 Ex NICs | 3 (1 prefill + 1 per decode board) |

### Full BOM (Excluding GPUs)
| Component | Qty | Unit Price | Total |
|---|---|---|---|
| ASRock Rack GNRD8-2L2T | 1 | ~$500–600 | ~$550 |
| Intel Xeon 6 6521P ES (R1S) | 1 | ~$400 | ~$400 |
| JGINYUE EPYC-H13 | 2 | ~$250 | ~$500 |
| EPYC 7302P ES | 2 | ~$75 | ~$150 |
| MCX516A-CDAT (CX5 Ex) | 3 | ~$150 used | ~$450 |
| DAC QSFP28 100G cable | 4 | ~$10 | ~$40 |
| DDR5 ECC (prefill node) | 4× 32GB | ~$50 | ~$200 |
| DDR4 ECC (decode nodes) | 2× 4× 16GB | ~$30 | ~$240 |
| **Total (no GPUs)** | | | **~$2,530** |

---

## Bandwidth Budget Summary

| Phase | MI50s | 100G Links | Per-MI50 KV BW | Concurrent Streams | 5090 Util |
|---|---|---|---|---|---|
| 1 | 2 | 2 (dedicated) | 12.5 GB/s ✅ | 2 | 14% |
| 2 | 4 | 2 (shared) | 6.25 GB/s ⚠️ | 4 | 29% |
| 3 | 6 | 4 (mixed) | 6.25–12.5 GB/s | 6 | 43% |
| 4 | 8 | 4 (shared) | 6.25 GB/s ⚠️ | 8 | 57% |

> **Note**: To restore dedicated 100G per MI50 at Phase 4, add a
> Mellanox SN2100 16-port 100G switch (~$500 used). Connect all 4 CX5 Ex
> ports from prefill + all 8 MI50 uplinks to the switch.
> Each MI50 then gets its own dedicated 12.5 GB/s path.

---

## KV Transfer Latency Reference (Gemma 4 26B FP8)

| Context | KV Size | @12.5 GB/s (dedicated) | @6.25 GB/s (shared) |
|---|---|---|---|
| 8K | 1,107 MB | 89ms | 177ms |
| 16K | 1,778 MB | 142ms | 284ms |
| 32K | 3,121 MB | 250ms | 496ms |
| 64K | 5,805 MB | 464ms | 928ms |

> KV sizes calculated from Gemma 4 26B A4B actual architecture:
> 62 layers (10 global + 52 local sliding window=1024), 16 KV heads, 256 head_dim, FP8.
> Local layers cap at 1024 tokens regardless of context length.

---

## Related Wiki Entries
- `cluster/Hardware_Disaggregated_Prefill_Decode.md` — original cluster design
- `cluster/JGINYUE_EPYC_H13_Motherboard_Analysis.md` — slot layout details
- `inference/KV_Cache_Transfer_RDMA_Analysis.md` — KV math and RDMA path analysis
- `hardware/MCX516A-CDAT_ConnectX5Ex_Analysis.md` — NIC specs and PCIe bandwidth
