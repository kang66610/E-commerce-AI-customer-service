"""Run acceptance checks in one disposable cluster, with separate PostgreSQL databases."""
import argparse
from contextlib import ExitStack, contextmanager
import os
from pathlib import Path
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from urllib.request import urlopen


ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
FRONTEND = ROOT / "frontend"
PY = sys.executable
FLASK = [PY, "-m", "flask", "--app", "app:create_app"]
FLAGS = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def run(args, cwd=BACKEND, **options):
    if Path(args[0]).name == "pg_ctl":
        # A Windows server child can inherit the control process's pipe indefinitely.
        subprocess.run(args, check=True, cwd=cwd, creationflags=FLAGS, stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL, **options)
        return
    result = subprocess.run(args, cwd=cwd, creationflags=FLAGS, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, **options)
    print(result.stdout.decode("utf-8", errors="replace"), flush=True)
    result.check_returncode()


@contextmanager
def process(cmd, cwd, log):
    with log.open("w", encoding="utf8") as output:
        task = subprocess.Popen(cmd, cwd=cwd, stdout=output, stderr=subprocess.STDOUT, creationflags=FLAGS)
        try:
            yield task
        finally:
            if task.poll() is None:
                task.terminate()
                task.wait(timeout=15)


def browser_tests(tmp, extra):
    api, web = port(), port()
    while web == api:
        web = port()
    os.environ.update(API_PROXY_TARGET=f"http://127.0.0.1:{api}", TEST_BASE_URL=f"http://127.0.0.1:{web}")
    sample = ROOT / ".runtime/vision-samples/keyboard.jpg"
    if sample.exists():
        os.environ.setdefault("TEST_VISION_IMAGE", str(sample))
    with ExitStack() as stack:
        services = [
            (FLASK + ["run", "--port", str(api), "--no-reload"], BACKEND),
            (FLASK + ["run-worker", "--local-routing"], BACKEND),
            (["node", "node_modules/vite/bin/vite.js", "--port", str(web)], FRONTEND),
        ]
        children = [stack.enter_context(process(cmd, cwd, tmp / f"server{i}.log"))
                    for i, (cmd, cwd) in enumerate(services)]
        for _ in range(120):
            time.sleep(.5)
            if any(p.poll() is not None for p in children):
                raise RuntimeError("Acceptance service exited")
            try:
                with urlopen(os.environ["TEST_BASE_URL"] + "/api/v1/health/workers", timeout=2) as response:
                    if response.status == 200:
                        break
            except OSError:
                continue
        else:
            raise RuntimeError("Worker or API not ready")
        run(["node", "node_modules/@playwright/test/cli.js", "test", "--workers=1",
             "--reporter=list", "--output", str(tmp / "e2e"), *extra], FRONTEND)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--suite", choices=["all", "postgres", "browser"], default="all")
    parser.add_argument("--pg-home", type=Path, default=ROOT / ".runtime/postgres/embedded_postgres/pginstall")
    args, extra = parser.parse_known_args()
    os.environ.update(MODEL_OFFLINE="1", PYTHONDONTWRITEBYTECODE="1", PYTHONIOENCODING="utf-8",
                      SECRET_KEY=secrets.token_hex(32), DEMO_PASSWORD="DemoShop!2026", RAG_ENABLED="1",
                      PGHOST="127.0.0.1", PGUSER="support_test", PGPORT=str(port()), PGPASSWORD=secrets.token_hex(16))
    os.environ.pop("TEST_POSTGRES_URL", None)
    with tempfile.TemporaryDirectory(prefix="support-acceptance-") as directory:
        tmp = Path(directory)
        home = args.pg_home.resolve()
        if os.name == "nt" and not str(home).isascii():
            home = Path(shutil.copytree(home, tmp / "postgres"))
        pg = home / "bin"
        data = tmp / "data"
        password = tmp / "password"
        password.write_text(os.environ["PGPASSWORD"], encoding="ascii")
        run([pg / "initdb", "-D", data, "-U", "support_test", "-A", "scram-sha-256",
             "--pwfile", password, "--locale=C", "-E", "UTF8", "--no-sync"], tmp)
        ctl = [pg / "pg_ctl", "-D", data, "-w"]
        run(ctl + ["start", "-o", f"-h 127.0.0.1 -p {os.environ['PGPORT']}", "-l", tmp / "pg.log"], tmp)
        try:
            for suite in ("postgres", "browser"):
                if args.suite not in ("all", suite):
                    continue
                database = f"support_test_{suite}"
                run([pg / "createdb", database], tmp)
                url = f"postgresql+psycopg://support_test@127.0.0.1:{os.environ['PGPORT']}/{database}"
                os.environ["DATABASE_URL"] = url
                run([PY, "-m", "alembic", "upgrade", "head"])
                run([PY, "-m", "alembic", "check"])
                run(FLASK + ["seed-demo"])
                if suite == "postgres":
                    run(FLASK + ["evaluate-rag", "--dataset", "tests/fixtures/retrieval.json", "--gate"])
                    run([PY, "-m", "pytest", "-p", "no:cacheprovider", "-q", "--tb=short",
                         "--basetemp", str(tmp / "pytest"), "tests/test_postgres_acceptance.py"],
                        env=dict(os.environ, TEST_POSTGRES_URL=url))
                else:
                    browser_tests(tmp, extra)
                    if not extra or "quality.spec.ts" in extra:
                        run(FLASK + ["evaluate-rag", "--reviewed", "--gate"])
        except Exception:
            for log in tmp.glob("server*.log"):
                print(log.read_text(encoding="utf8", errors="replace")[-900:])
            raise
        finally:
            run(ctl + ["stop", "-m", "fast"], tmp)


if __name__ == "__main__":
    main()
