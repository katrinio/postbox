"""The logs of the real server: no codes, tokens or data of users, and still enough to find a failure."""

import json
import os
import socket
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[2]
SUMMARY = ROOT / "scripts" / "deploy_summary.py"


@pytest.fixture(scope="module")
def server(tmp_path_factory):
    folder = tmp_path_factory.mktemp("logs")
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    env = {
        **os.environ,
        "POSTBOX_DATABASE_URL": f"sqlite+aiosqlite:///{folder / 'postbox.db'}",
        "POSTBOX_JWT_SECRET_KEY": "SYNTHETIC-jwt-secret-at-least-32-characters",
        "POSTBOX_ADMIN_TOKEN": "SYNTHETIC-admin-token",
        "POSTBOX_REGISTRATION_MODE": "invite",
        "POSTBOX_COOKIE_SECURE": "false",
        "POSTBOX_API_PORT": str(port),
        "POSTBOX_API_RELOAD": "false",
        "POSTBOX_VERSION": "v1.2.3",
        "LOG_LEVEL": "DEBUG",  # the most that may ever be written
    }
    for provider in ("GOOGLE", "TELEGRAM"):
        env[f"POSTBOX_{provider}_CLIENT_ID"] = f"{provider.lower()}-client"
        env[f"POSTBOX_{provider}_CLIENT_SECRET"] = f"SYNTHETIC-{provider}-secret"
        env[f"POSTBOX_{provider}_REDIRECT_URI"] = f"http://test/auth/{provider.lower()}/callback"
    migration = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert migration.returncode == 0, migration.stderr
    answers = folder / "answers.json"
    done = subprocess.run(
        [sys.executable, str(Path(__file__).with_name("log_scenario.py")), str(folder / "postbox.db"), str(answers)],
        cwd=folder,  # without the .env of the developer
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    codes = answers.with_suffix(".codes").read_text().split()
    return json.loads(answers.read_text()), done.stdout, done.stderr, codes, migration


def test_sign_in_and_invitations_work(server):
    answers = server[0]
    for provider in ("google", "telegram"):
        assert answers[f"{provider} accepted start"][0] == 303
        assert answers[f"{provider} without invitation"] == [303, "/login?error=invite"]
        assert answers[f"{provider} invitation"] == [303, "/login"]
        assert answers[f"{provider} refused"] == [303, f"/login?error={provider}"]
        assert answers[f"{provider} accepted"] == [303, "/"]
        assert answers[f"{provider} journal"][0] == 200
    assert answers["wrong invitation"] == [303, "/login?error=invite"]
    assert answers["wrong state"] == [303, "/login?error=google"]
    assert answers["ready"][0] == answers["referer"][0] == 200
    assert answers["not found"][0] == 404
    assert answers["application error"][0] == 500


def test_no_secrets_or_personal_data(server):
    _, stdout, stderr, codes, _ = server
    assert len(codes) == 2
    for text in ("SYNTHETIC", "7770001777", "7770002777", *codes):
        assert text not in stdout + stderr


def test_failures_can_be_found(server):
    _, stdout, _, _, _ = server
    records = [json.loads(line) for line in stdout.splitlines()]
    assert {(record["service"], record["version"]) for record in records} == {("postbox", "v1.2.3")}
    requests = {(r["route"], r["status"]): r for r in records if r["message"] == "Request finished"}
    assert {("/invite/{code}", 303), ("/auth/google/callback", 303), ("<unmatched>", 404)} <= requests.keys()
    messages = [record["message"] for record in records]
    assert "Google authentication failed: HTTPStatusError" in messages
    assert "Telegram authentication failed: HTTPStatusError" in messages
    [error] = [record for record in records if record["level"] == "ERROR"]
    assert error["error_type"] == "OperationalError"
    assert "SQLITE_ERROR: no such table" in error["stack"]
    assert error["request_id"] == requests["/correspondent/{correspondent_id}", 500]["request_id"]


def test_migrations_log_to_stderr(server):
    migration = server[4]
    assert migration.stdout == ""
    assert {json.loads(line)["service"] for line in migration.stderr.splitlines()} == {"postbox"}


def fake_docker(folder: Path, log: str, container: str = "abc") -> str:
    (folder / "log").write_text(log)
    docker = folder / "docker"
    docker.write_text(
        f'#!/bin/sh\ncase "$1" in\n  compose) echo "SYNTHETIC warning" >&2; echo "{container}";;\n'
        f'  inspect) echo "status=running health=unhealthy";;\n  logs) cat "{folder}/log" >&2;;\nesac\n'
    )
    docker.chmod(0o755)
    env = {**os.environ, "PATH": f"{folder}:{os.environ['PATH']}"}
    done = subprocess.run([sys.executable, str(SUMMARY)], env=env, capture_output=True, text=True, check=True)
    assert done.stderr == ""
    return done.stdout


def test_deploy_summary_shows_counts_only(server, tmp_path):
    shown = fake_docker(tmp_path, server[1] + "Traceback SYNTHETIC\n[1]\n")
    assert "status=running health=unhealthy" in shown
    assert "    1 ERROR uvicorn.error OperationalError" in shown
    assert "    1 HTTP 500 /correspondent/{correspondent_id}\n" in shown
    assert "    2 lines that are not JSON records" in shown
    assert "SYNTHETIC" not in shown


def test_deploy_summary_without_a_container(tmp_path):
    assert fake_docker(tmp_path, "", container="") == "postbox: no container\n"
