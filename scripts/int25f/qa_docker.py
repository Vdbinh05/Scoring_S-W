"""Limit Docker audit tools to a project explicitly created for INT-25F."""

import os
import re
from pathlib import Path


def compose_command():
    path = Path(os.environ["LUMIBAND_QA_ENV"]).resolve(strict=True)
    root = Path(os.environ["LUMIBAND_QA_ROOT"]).resolve(strict=True)
    values = dict(line.split("=", 1) for line in path.read_text(encoding="utf-8-sig").splitlines()
                  if "=" in line and not line.startswith("#"))
    project = values["LUMIBAND_PROJECT"]
    if not re.fullmatch(r"lumiband-int25f-[a-z0-9-]+", project) or "demo" in project:
        raise ValueError("Select an isolated INT-25F Compose project.")
    return ["docker", "compose", "--env-file", str(path), "-p", project, "-f",
            str(root / "infrastructure" / "compose.fullstack.yml")]


def postgres_command():
    return [*compose_command(), "exec", "-T", "postgres", "psql", "-X", "-qAt", "-v", "ON_ERROR_STOP=1", "-U", "lumiband", "-d", "lumiband"]
