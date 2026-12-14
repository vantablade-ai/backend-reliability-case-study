# Backend Reliability Engineering | Production Case Study

Selected reliability mechanisms implemented in **VantaBlade’s private production backend**, specifically Reactive Radar, the external-signal subsystem of the internal commercial intelligence and acquisition platform (RAD). Reactive Radar repeatedly collects external observations, derives records for operator review, and delivers notifications. This case study isolates the persistence and recovery decisions that keep repeated or interrupted work consistent.

**Stack:** Python · FastAPI · PostgreSQL · Supabase · background workers · API integrations.

[Engineering portfolio](https://github.com/vantablade-ai/engineering-portfolio) · [GitHub profile](https://github.com/vantablade-ai)

This case study complements four standalone public engineering proofs; it is distinguished by its production-derived provenance and PostgreSQL-oriented reliability mechanisms.

## Engineering challenges

Repeated collection can produce duplicate records and alerts. A worker can fail after storing an observation but before finishing its processing. Competing workers can race, and expired workers can resume after another worker takes ownership. Provider failures need recoverable state without unbounded retries or sensitive response bodies in logs.

## Implemented solutions

| Mechanism in RAD | Engineering decision | Public evidence |
|---|---|---|
| Revision-aware idempotency | Unique source identity; hash material fields; skip unchanged work only after completing that revision. | [Python](examples/idempotency.py), [SQL](examples/reliability.sql), [tests](tests/test_idempotency.py) |
| PostgreSQL concurrency control | `FOR UPDATE SKIP LOCKED` claims; expiring leases; owner/worker/expiry checks inside write transactions; revision comparisons. | [SQL](examples/reliability.sql), [database tests](tests/test_postgres.py) |
| Durable recovery | Reserve attempts before work; fence settlement by attempt number and timestamp; persist retry deadlines; stop after five failed attempts. | [Python](examples/durable_processing.py), [tests](tests/test_durable_processing.py) |
| Notification deduplication | Unique delivery identity, serialized creation, leased claims, retry budget, and a stable provider idempotency key. | [Python](examples/notifications.py), [tests](tests/test_notifications.py) |
| Safe diagnostics | Finite error codes and selected structured fields preserve failure identity without copying arbitrary exception text. | [Python](examples/diagnostics.py), [tests](tests/test_diagnostics.py) |

## Architecture

```mermaid
flowchart LR
    A[Due source in PostgreSQL] --> B[Claim lease / skip locked]
    B --> C[Fetch external observations]
    C --> D[Atomic upsert / compare revision]
    D --> E{Current revision complete?}
    E -- Yes --> F[Skip repeated work]
    E -- No --> G[Process / persist / enqueue notification]
    G --> H[Mark revision complete]
    G -- Interrupted --> I[Incomplete revision remains retryable]
    I --> A
    C -- Provider failure --> J[Persist backoff deadline]
    J --> A
    G --> K[Durable notification delivery]
    K -- Retryable failure --> K
    K -- Budget or age limit --> L[Stop / suppress]
```

[Architecture and failure boundaries](docs/architecture.md) · [Implementation evidence and tradeoffs](docs/implementation-notes.md).

## Production relevance

These mechanisms transfer to duplicate SaaS submissions, webhook ingestion, messaging workflows, payment event processing, private report delivery, and CRM synchronization. Each application needs its own identity rules, authorization checks, and provider recovery policy. These are adaptation targets; this repository does not claim RAD implements each workflow or demonstrate Meta Business Messaging or GoHighLevel integrations.

## Verification

Executed on Python 3.14.4:

```bash
python3 -m unittest discover -s tests -v
```

**26 passed; 18 PostgreSQL integration tests skipped.** Python tests verify orchestration and test-runner safeguards. PostgreSQL locking, transaction behavior, and the adapted SQL have **not been executed here**: PostgreSQL binaries are absent and dependency installation is blocked in this environment. The [disposable-cluster runner](scripts/run_postgres_tests.py) creates a new socket-only database and requires zero skipped tests for full verification. Its PostgreSQL startup path remains unverified. Production behavior is supported by inspected source, migrations, and test definitions, not a fresh deployment audit. [Exact results and database test instructions](docs/verification.md).

## Confidentiality

The full backend remains private. Every public implementation is labeled **Faithful adaptation of a production implementation**; none is presented as a verbatim extract. Examples use synthetic data and omit proprietary qualification, scoring, customer information, credentials, and infrastructure. Source provenance is recorded in [implementation notes](docs/implementation-notes.md). The private repository was inspected read-only; nothing was committed or pushed.
