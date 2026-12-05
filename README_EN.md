# Interface Fault Triage & Raw-Text Retrieval

## What & Who

Hospital IT interface-operations staff start each morning with last night's ESB/gateway call log. One command turns that log into an evidence pack grouped by root cause: every group carries line-numbered evidence and a one-line attribution draft, no error row is dropped, and any raw message can be retrieved verbatim by its key. After a human confirms the groups, one idempotent write opens ITSM tickets and captures receipt numbers; re-running the same batch never opens a second ticket. It is a batch CLI plus an exported evidence pack, with no web dashboard and no always-on service.

## Core Capabilities

- Three read-only ingestion forms (file drop csv/jsonl/xlsx, read-only SQL view, ESB REST API) producing one identical internal record shape, verified field-by-field.
- Two-level gate: error/timeout rows are hard-retained before redundancy estimation; low-value success rows keep only a retrieval key. Count identity always holds.
- Three-layer root-cause merge: error-code clustering, template-normalized clustering, and model semantic draft that never advances state.
- Verbatim raw-text store keyed by sha256, retrievable and checkable against `sha256sum`.
- Pairwise evaluation against a human-labeled gold set; before/after parity gate at 0.90 rejects any pack whose conclusions are not reproducible.
- Human confirmation gate before ITSM write; idempotency key, backoff retry, receipt validation, and pending-writeback fallback.
- Field-level desensitization with pre-export residual scan. Structured JSON logs and run summaries.

## Quick Start

```bash
pip install -e .
fault-triage triage --input tests/samples/esb_flow_sample.csv --out out/ --state state/
fault-triage retrieve --cache-key sha256:... --state state/
python3 -m pytest tests/ -q
```

See `README.md` (Chinese) for full configuration, scenarios, output samples, and architecture.

## Repository Layout

```
interface-fault-triage/
├── src/fault_triage/   # CLI, ingestion, gate, store, merge, model gateway, export
├── tests/              # gold set, stress set, samples, test modules
├── docs/               # design, concepts, real-run screenshots, benchmark
├── scripts/            # sample generator, benchmark, screenshot capture
├── tokens.json         # shared design tokens
└── README.md           # full Chinese documentation
```

Full documentation: see README.md (Chinese).

---

## Follow Us

Scan the QR code to follow our official account for updates and community access:

![Follow Us](qrcode.jpg)