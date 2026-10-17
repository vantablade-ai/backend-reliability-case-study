# Verification record

Executed October 17, 2026, from the public repository, using Python 3.14.4:

```bash
python3 -m unittest discover -s tests -v
```

Result: **40 discovered, 22 passed, 18 skipped, 0 failures/errors**. All skipped tests are in `test_postgres.py`; `CASE_STUDY_TEST_DSN` was unset. The standard-library tests require no installed packages and make no network requests.

| Evidence | What it verifies | What it does not verify |
|---|---|---|
| Executed Python unit tests | Skip/completion ordering, processing failure behavior, recovery settlement identity, terminal/error classification, provider deadline precedence, delivery retry key stability, selected diagnostic fields | Database transactions, concurrent workers, actual provider dedupe |
| Authored PostgreSQL integration tests, skipped | Intended coverage: duplicate upserts, concurrent creation, locked claims, expired leases, rollback, stale revisions/attempts, retry exhaustion, notification dedupe/suppression | No database result was obtained in this environment |
| Private implementation/migration/history review | Mechanisms exist in RAD source; mapping and differences are documented | Current production schema, deployed runtime, provider contract, measured performance |
| Private test review | Existing regression scenarios and database test definitions | Private test execution or their current pass rate |

## Run the database tests

Use a disposable **local** PostgreSQL instance with its Unix socket under `/tmp/`, and a fresh database named `reliability_case_study_test`. PostgreSQL server/client installation is environment-specific. No production or remote database is accepted. Example commands below assume PostgreSQL tools and Python 3.12 are already installed:

```bash
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
mkdir -p /tmp/reliability-case-study-socket
initdb -D /tmp/reliability-case-study-pgdata --auth-local=trust --auth-host=reject
pg_ctl -D /tmp/reliability-case-study-pgdata \
  -o "-k /tmp/reliability-case-study-socket -p 55439 -c listen_addresses=''" -w start
createdb -h /tmp/reliability-case-study-socket -p 55439 reliability_case_study_test
CASE_STUDY_TEST_DSN="host=/tmp/reliability-case-study-socket port=55439 dbname=reliability_case_study_test user=$(id -un)" \
  .venv/bin/python -m unittest discover -s tests -v
pg_ctl -D /tmp/reliability-case-study-pgdata -m fast -w stop
```

These setup commands were **not executed here**. The test fixture creates only the `reliability_example` schema, refuses to overwrite an existing schema, truncates its own tables between tests, and drops its schema on normal completion. It also refuses ambient `PG*` variables so libpq defaults cannot redirect a validated local DSN. After an interrupted run, use a new disposable database rather than pointing the harness at existing data. Never reuse a production DSN. An opted-in connection/dependency/schema error fails the suite instead of silently skipping it.

`requirements.txt` pins the optional psycopg driver; dependency installation was not performed here. The Python examples are a runnable orchestration layer and SQL harness, not an application server. FastAPI/Supabase SDKs are unnecessary for these tests.

## Release review

The authored public files were read and checked against the source mapping. They contain synthetic identifiers, no real payloads, customer/contact data, operational URLs, scoring algorithms, environment files, or credentials. Pattern scanning supplements that content review. Local agent/configuration directories are ignored. Private file hashes and Git status were compared with the recorded read-only baseline; existing private changes were preserved.

This is ready for publication **with its stated verification limits**. Execute the PostgreSQL tests before claiming the public SQL has been validated. No deployment, production metrics, webhook signature verification, payment correctness, report access controls, Meta Business Messaging, or GoHighLevel implementation is demonstrated by this repository.
