"""Why the container is not healthy, for a CI log that anyone can read.

Prints the state of the container and counts of its log records. Never a line of the log itself, a message or the
text of an error: those stay on the server. Runs on the server with its own Python, standard library only.
"""

import json
import subprocess
from collections import Counter

STATE = (
    "status={{.State.Status}} health={{if .State.Health}}{{.State.Health.Status}}{{else}}none{{end}} "
    "exit_code={{.State.ExitCode}} oom_killed={{.State.OOMKilled}} restarts={{.RestartCount}}"
)


def docker(*args: str, errors: int = subprocess.DEVNULL) -> str:
    done = subprocess.run(["docker", *args], stdout=subprocess.PIPE, stderr=errors, check=False)
    return done.stdout.decode(errors="replace") if done.returncode == 0 else ""


def summary(log: str) -> Counter[str]:
    found: Counter[str] = Counter()
    for line in log.splitlines():
        try:
            record = json.loads(line)
        except ValueError:
            record = None
        if not isinstance(record, dict) or "level" not in record:
            found["lines that are not JSON records"] += 1
        elif record["level"] in ("WARNING", "ERROR", "CRITICAL"):
            found[f"{record['level']} {record.get('component')} {record.get('error_type', '')}".rstrip()] += 1
        elif isinstance(record.get("status"), int) and record["status"] >= 500:
            # The route is a template such as /invite/{code}, never the address.
            found[f"HTTP {record['status']} {record.get('route')}"] += 1
    return found


def main() -> None:
    container = docker("compose", "ps", "--all", "--quiet", "postbox").strip()
    if not container:
        print("postbox: no container")
        return
    print("postbox:", docker("inspect", "--format", STATE, container).strip() or "unknown state")
    for what, count in summary(docker("logs", "--tail", "2000", container, errors=subprocess.STDOUT)).most_common(20):
        print(f"{count:5} {what}")
    print("The log itself is on the server: docker compose logs postbox")


if __name__ == "__main__":
    main()
