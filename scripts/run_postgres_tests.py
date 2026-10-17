"""Run all tests against a new disposable, socket-only PostgreSQL cluster.

Requires installed PostgreSQL binaries and the requirements.txt driver. Never
uses an existing cluster or a supplied connection string. This is test tooling,
not an extract or adaptation of the production implementation.
"""

import argparse
import importlib.util
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
DATABASE = "reliability_case_study_test"
TEST_PROGRAM = """
import sys
import unittest
suite = unittest.defaultTestLoader.discover('tests')
result = unittest.TextTestRunner(verbosity=2).run(suite)
if result.skipped:
    print('Full PostgreSQL verification requires zero skipped tests.', file=sys.stderr)
sys.exit(0 if result.wasSuccessful() and not result.skipped else 1)
"""


def clean_environment(environment):
    """Discard libpq defaults and application connection variables."""
    return {
        key: value for key, value in environment.items()
        if not key.startswith(("PG", "SUPABASE"))
        and key not in ("DATABASE_URL", "CASE_STUDY_TEST_DSN")
    }


def postgres_tools(directory=None):
    result = {}
    for name in ("initdb", "pg_ctl", "createdb", "psql"):
        path = str(Path(directory) / name) if directory else shutil.which(name)
        if not path or not Path(path).is_file() or not os.access(path, os.X_OK):
            raise RuntimeError(f"Missing PostgreSQL tool: {name}; use --pg-bin if needed")
        result[name] = path
    return result


def interrupt(signum, frame):
    raise SystemExit(128 + signum)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pg-bin", help="Directory containing installed PostgreSQL executables")
    args = parser.parse_args(argv)
    try:
        tools = postgres_tools(args.pg_bin)
        if importlib.util.find_spec("psycopg") is None:
            raise RuntimeError("Install requirements.txt in this Python environment first")
        if os.geteuid() == 0:
            raise RuntimeError("Run as an ordinary user; initdb refuses root")
    except RuntimeError as exc:
        print(f"PostgreSQL verification unavailable: {exc}", file=sys.stderr)
        return 2

    environment = clean_environment(os.environ)
    # mkdtemp is exclusive, mode 0700. No fixed data directory can be reused.
    temporary = Path(tempfile.mkdtemp(prefix="rad-pg-", dir="/tmp"))
    data = temporary / "data"
    socket = temporary / "socket"
    socket.mkdir(mode=0o700)
    started = False
    stop_ok = True
    result = 1
    previous_handler = signal.signal(signal.SIGTERM, interrupt)

    def run(command, **kwargs):
        return subprocess.run(command, env=environment, cwd=ROOT, check=True, **kwargs)

    try:
        run([tools["initdb"], "-D", str(data), "--username=case_study_runner",
             "--auth-local=trust", "--auth-host=reject", "--encoding=UTF8", "--no-locale"], timeout=45)
        # PostgreSQL startup options are parsed by pg_ctl, so use only generated
        # paths with no spaces and fixed options. TCP is explicitly disabled.
        started = True
        run([tools["pg_ctl"], "-D", str(data), "-l", str(temporary / "server.log"),
             "-o", f"-k {socket} -p 55439 -c listen_addresses=''", "-w", "-t", "15", "start"], timeout=25)
        local = ["-h", str(socket), "-p", "55439", "-U", "case_study_runner"]
        run([tools["createdb"], *local, DATABASE], timeout=10)
        run([tools["psql"], "-X", *local, "-d", DATABASE, "-v", "ON_ERROR_STOP=1",
             "-c", "SELECT version(); SHOW listen_addresses; SHOW unix_socket_directories;"], timeout=10)
        environment["CASE_STUDY_TEST_DSN"] = (
            f"host={socket} port=55439 dbname={DATABASE} user=case_study_runner"
        )
        result = subprocess.run([sys.executable, "-c", TEST_PROGRAM],
                                cwd=ROOT, env=environment, timeout=55).returncode
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as exc:
        print(f"Local verification failed: {type(exc).__name__}", file=sys.stderr)
    finally:
        if started and (data / "postmaster.pid").exists():
            try:
                # Never interrupt the shutdown path with our SIGTERM handler.
                signal.signal(signal.SIGTERM, signal.SIG_IGN)
                run([tools["pg_ctl"], "-D", str(data), "-m", "fast", "-w", "-t", "15", "stop"], timeout=25)
            except (subprocess.CalledProcessError, subprocess.TimeoutExpired):
                stop_ok = False
                print(f"Shutdown failed; retained disposable cluster at {temporary}", file=sys.stderr)
        signal.signal(signal.SIGTERM, previous_handler)
        if stop_ok:
            shutil.rmtree(temporary)
    return result if stop_ok else 1


if __name__ == "__main__":
    sys.exit(main())
