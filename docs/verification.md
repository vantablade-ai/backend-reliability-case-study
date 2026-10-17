# Verification record

Executed October 17, 2026, from the public repository, using Python 3.14.4:

```bash
python3 -m unittest discover -s tests -v
```

Latest result: **44 discovered, 26 passed, 18 skipped, 0 failures/errors**. All skipped tests are in `test_postgres.py`; `CASE_STUDY_TEST_DSN` was unset. The 26 passes include 22 orchestration/diagnostic tests and four new runner-safeguard tests. The standard-library tests require no installed packages and make no network requests.

The follow-up attempt to complete PostgreSQL verification was blocked by this execution environment:

- `initdb`, `pg_ctl`, `createdb`, `psql`, and the PostgreSQL server were absent from available system paths and caches. No container runtime was available.
- A fresh virtual environment was created outside the repository. Installing `requirements.txt` with pip failed with no matching distribution available; a separate public package-index request failed DNS resolution. This does not establish a defect in the pinned driver version.
- `python3 scripts/run_postgres_tests.py` exited **2**, reporting missing `initdb`, before creating a cluster or opening a connection.
- No PostgreSQL server was started and no database, local or remote, was contacted. The private backend was not modified.

Additional checks: `python3 -m compileall -q examples tests scripts` and `git diff --check` passed. Content, whitespace, and local Markdown links were also checked separately. PostgreSQL verification remains incomplete; the skipped tests are not counted as passes.

| Evidence | What it verifies | What it does not verify |
|---|---|---|
| Executed Python unit tests | Skip/completion ordering, processing failure behavior, recovery settlement identity, terminal/error classification, provider deadline precedence, delivery retry key stability, selected diagnostic fields | Database transactions, concurrent workers, actual provider dedupe |
| Executed runner-safeguard tests | Removal of inherited connection settings, explicit binary-directory handling, executable checks, failure before cluster creation when tools are missing | Actual PostgreSQL startup, cleanup after a running server, or database test execution |
| Authored PostgreSQL integration tests, skipped | Intended coverage: duplicate upserts, concurrent creation, locked claims, expired leases, rollback, stale revisions/attempts, retry exhaustion, notification dedupe/suppression | No database result was obtained in this environment |
| Private implementation/migration/history review | Mechanisms exist in RAD source; mapping and differences are documented | Current production schema, deployed runtime, provider contract, measured performance |
| Private test review | Existing regression scenarios and database test definitions | Private test execution or their current pass rate |

## Run the database tests

Use the [disposable-cluster runner](../scripts/run_postgres_tests.py). PostgreSQL server/client installation is environment-specific. The following commands assume PostgreSQL tools and Python 3.12 are already installed:

```bash
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python scripts/run_postgres_tests.py
# If PostgreSQL tools are outside PATH, supply their installed directory:
# .venv/bin/python scripts/run_postgres_tests.py --pg-bin /usr/lib/postgresql/18/bin
```

The runner was executed here only through its missing-prerequisite failure path. Its complete startup/test/shutdown path has **not been executed**. It is test tooling, not production-derived evidence.

The runner creates an exclusive, mode-0700 directory under `/tmp/`, initializes a new cluster, disables TCP listening, and uses only its private Unix socket. It discards inherited `PG*`, Supabase, `DATABASE_URL`, and test-DSN settings. It creates `reliability_case_study_test` in that new cluster, prints server/socket configuration, and runs the entire suite with the current Python interpreter. Any skipped test makes the full-verification run fail. Normal completion, test failures, and handled interruption use a shutdown path before deleting the temporary directory. If shutdown fails, it reports and retains the cluster directory rather than deleting live database files. An uncatchable process termination still requires local cleanup.

The test fixture additionally refuses remote hosts, unexpected connection options, ambient `PG*` settings, and an existing example schema. It truncates its own tables between tests and drops its schema on normal completion. No application environment file is loaded. An opted-in connection/dependency/schema error fails the suite instead of silently skipping it. Never point the direct test harness at application data; use the runner's fresh cluster.

`requirements.txt` pins the optional psycopg driver; installation was attempted but did not succeed here. The Python examples are an orchestration layer and SQL harness, not an application server. FastAPI/Supabase SDKs are unnecessary for these tests.

## Release review

The authored public files were read and checked against the source mapping. They contain synthetic identifiers, no real payloads, customer/contact data, operational URLs, scoring algorithms, environment files, or credentials. Pattern scanning supplements that content review. Local agent/configuration directories are ignored. Private file hashes and Git status were compared with the recorded read-only baseline; existing private changes were preserved.

The source-backed case study remains publishable **with its stated verification limits**, but the requested PostgreSQL verification milestone is **not complete**. Run the disposable-cluster command successfully before describing the public SQL or database behavior as execution-verified. No deployment, production metrics, webhook signature verification, payment correctness, report access controls, Meta Business Messaging, or GoHighLevel implementation is demonstrated by this repository.
