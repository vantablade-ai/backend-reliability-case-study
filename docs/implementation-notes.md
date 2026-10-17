# Implementation evidence and tradeoffs

Evidence was inspected on October 17, 2026, at private backend revision `69e95f2`, including the October 7 hardening commit `6ca2ab7`. The private working tree already contained unrelated changes. The mechanisms below were traced through implementation, forward migrations, test definitions, and the RAD contract. Test definitions establish available coverage; their presence is not a claim that those private tests passed during this work.

Only module basenames and function names are published here. Absolute private paths, infrastructure, payloads, and business qualification rules are omitted. All public Python and SQL implementations are **Faithful adaptations of a production implementation**. Tests are newly written for these adaptations.

## 1. Revision-aware idempotency

**Problem:** A recurring collector sees unchanged observations. Reprocessing each observation repeats database work and can re-enter notification creation. Simply ignoring duplicates is also unsafe: an earlier attempt may have persisted the observation before failing downstream.

**Source:** `service.py::ReactiveRadarService.ingest`, repository `signal_upsert` / `complete_signal_processing`, and the October 7 migration's `upsert_rad_radar_signal` / `complete_rad_radar_signal_processing`.

**Mechanism:** PostgreSQL enforces uniqueness on owner, source key, and external ID. The upsert hashes normalized material using JSONB/MD5, excluding last-seen and processing bookkeeping. An unchanged observation refreshes last-seen without incrementing its revision. Completion is stored separately and only after assessment and notification creation return. A conditional update marks only the revision actually processed. MD5 is a material change detector; the unique constraint is the identity authority.

**Edge cases:** Changed content, location, metadata, closure/retraction, and provider update times can require processing again. An unchanged but incomplete revision must retry. In RAD, missing canonical relationships and due maintenance can also require work; pending retries and terminal maintenance states have additional ownership rules. Historical observations are not automatically certified complete. Manual ingestion without a source lease does not take the worker's skip path.

**Adaptation:** The SQL accepts a generic material object, includes only the revision/completion decision, and always requires a valid source lease. It omits canonical relationship repair and maintenance overrides. `idempotency.py` retains the strict no-lease orchestration branch for comparison, but the included PostgreSQL adapter is worker-only. It surfaces the completion boolean that RAD's service currently ignores. A false completion result leaves the newer revision retryable; it does not undo prior processing.

**Available private tests:** `test_unchanged_completed_duplicate_does_not_assess_or_notify`, `test_changed_duplicate_still_processes`, `test_hardening_real_upsert_material_revision_and_completion`, and `test_hardening_completion_lease_fence_and_attempt_fence`.

## 2. PostgreSQL claims and stale-write prevention

**Problem:** Two workers can select the same due source. A worker whose lease expires may resume and try to persist stale results.

**Source:** Initial Radar migration's `claim_rad_radar_sources`, `assert_rad_radar_lease`, and `renew_rad_radar_lease`; hardening migrations' signal/candidate persistence; `worker.py::run_claimed_source`.

**Mechanism:** A CTE selects due, enabled, non-backoff rows with `FOR UPDATE SKIP LOCKED`, then updates their lease owner and deadline in the same statement. Claiming does not advance the schedule permanently. Protected mutations lock and check the source lease in the same transaction. Candidate persistence also validates expected candidate and supporting signal revisions. Owner-scoped transaction advisory locks serialize identity decisions, including decisions made before a row exists.

**Edge cases:** Disabled sources, future schedules, active leases, and provider backoff prevent claims. An expired lease permits reclamation. Transactions must remain short: PostgreSQL `now()` is the transaction start time. Owner-wide advisory locks trade throughput for consistent cross-source identity decisions. Hash collisions can serialize unrelated work. Lock ordering still matters; deadlock/serialization errors need recoverable handling.

**Adaptation:** Fixed one-source claims and five-minute source leases reduce configuration. Only signal revision completion is modeled; full candidate assessment CAS and identity grouping are omitted. Source checks use worker identity and expiry, not a unique token for every lease acquisition. Production worker IDs are process UUIDs. Neither implementation is presented as fencing arbitrary same-ID lease reuse.

**Available private tests:** concurrent claims and owner scope, crashed poll recovery, candidate rollback/stale signal rejection, and cross-source serialized group creation in `test_reactive_radar_postgres.py`.

PostgreSQL's [locking documentation](https://www.postgresql.org/docs/current/explicit-locking.html) and [SELECT reference](https://www.postgresql.org/docs/current/sql-select.html) explain the underlying primitives. The latter describes `SKIP LOCKED` as useful for queue consumers; it does not provide a consistent general-purpose snapshot.

## 3. Durable maintenance attempts and bounded recovery

**Problem:** Invalid or incomplete historical state must not repeatedly crash maintenance or regain actionability merely because another poll sees it.

**Source:** October 7 `begin_rad_radar_revalidation` / `finish_rad_radar_revalidation`; `service.py::revalidate_candidate`; repository due-review queries; worker `backoff`.

**Mechanism:** Begin locks the candidate, reserves an attempt, and persists a five-minute crash deadline before Python does work. Settlement checks the attempt number and timestamp. Recoverable failures persist delays of 5 minutes, 15 minutes, 1 hour, and 6 hours. The fifth failure is terminal. Repeated crashes also exhaust the reserved-attempt budget. Successful recovery resets the budget and clears pending/error/deadline while retaining last-attempt time. Pending/terminal records cannot notify or promote. Promoted, reserved, and merged histories are excluded from this maintenance path.

**Edge cases:** Failure to settle leaves the reservation recoverable after its deadline. A late completion from an earlier attempt is rejected once a newer attempt exists. Settlement is not a one-use token: RAD checks attempt identity, without an additional pending/consumed check. Unknown errors become safe system diagnostics rather than invented business rejection reasons. Terminal failures need operator investigation; normal polling does not reset them.

**Adaptation:** `recovery_tasks` contains only retry metadata. Private candidate lifecycle restoration, protected-history exclusions, scoring, and policy validation are omitted. `TerminalFailure` is a synthetic substitute for explicit missing-evidence/policy outcomes. Success in this table means retry processing settled, not that a business record is qualified. The Python backoff example separately preserves the source scheduler's exponential cap and longer provider deadline; it is not the maintenance retry schedule.

**Available private tests:** `test_hardening_unknown_failure_is_persisted_bounded_and_never_notifies`, invalid legacy settlement, reconstruction after revision conflict, and attempt fencing.

## 4. Notification identity and delivery recovery

**Problem:** Reassessment, priority changes, concurrent collectors, and transport failures can duplicate alerts or deliver notifications that are no longer useful.

**Source:** Radar migrations' `notify_rad_radar_candidate` and `claim_rad_radar_notifications`; `notifications.py::deliver_notifications`; reporting `_send_email_common` provider request helper.

**Mechanism:** Creation locks the subject, checks eligibility, and uses an idempotency key derived from candidate, priority, and policy version with `ON CONFLICT DO NOTHING`. The later wrapper also suppresses new priority alerts if an in-app alert was already sent or acknowledged. Email claims use due times, `SKIP LOCKED`, 60-second leases, and bounded attempts. Pending/failed deliveries older than 23 hours are suppressed. The sender receives a stable key derived from the notification row. Failed sends schedule capped exponential retries.

**Edge cases:** Pending maintenance, inactivity, stale priority, and expired evidence can suppress email. Once in-app creation succeeds, a later priority change does not automatically generate another alert. The Python settlement update checks owner, worker, and prior status; it does not compare the attempt number or lease deadline. A changed worker is blocked, but reuse of the same worker ID is a weaker boundary. A provider acceptance followed by a local crash still depends on the provider honoring the stable key. This review did not verify its retention semantics or live delivery behavior.

**Adaptation:** Separate channel rows and a composite unique key replace the production string key. Synthetic task readiness replaces private candidate freshness/eligibility logic. Both channels are always created together; optional email configuration and real payload formatting are omitted. No external request is made. Sent/acknowledged in-app suppression and the 23-hour claim window are preserved. `notification-<id>` replaces the production key prefix. The direct database adapter returns a boolean for settlement; RAD's repository raises a conflict if the conditional update affects no row.

**Available private tests:** notification dedupe/priority transition, bounded delivery claims, inactive/stale suppression, and runtime notification tests in `test_reactive_radar.py`.

## 5. Diagnostics that preserve failure context

**Problem:** Broad failures can conceal the stage and identity of persisted work, while arbitrary exception strings can expose provider bodies or secrets.

**Source:** `errors.py::classify_radar_exception`, `logging.py::RadarLogFormatter`, worker per-item failure context, and provider request diagnostics introduced in `6ca2ab7`.

**Mechanism:** Known error codes and SQLSTATEs map to finite classifications; unexpected exceptions become `unknown_processing_error`. Structured records retain selected IDs, exception class, attempts, timing, status, and duplicate/processing counts. Raw exception strings and arbitrary payload fields are excluded by the inspected call sites and formatter field list. This is controlled logging, not universal redaction of arbitrary values passed under an allowed key.

**Adaptation:** A small classifier and JSON serializer retain the mechanism with reduced code and field sets. Provider adapters and HTTP retry code are omitted. RAD's HN adapter has a separate bounded transient retry loop with jitter and hands long provider deadlines back to persisted scheduling; no public test here claims to verify that adapter.

**Available private tests:** unknown error safety, structured log field filtering, transient disconnect/503 recovery, invalid-feed/non-retryable errors, and provider Retry-After scheduling in `test_reactive_radar_hardening.py`.
