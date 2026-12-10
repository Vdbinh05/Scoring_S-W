"""Expire exactly one synthetic session inside the selected QA database."""

import re
import subprocess
import sys

from qa_docker import postgres_command

token_hash = sys.stdin.read().strip()
assert re.fullmatch(r"[0-9a-f]{64}", token_hash)
statement = (
    "WITH changed AS (UPDATE auth_sessions SET expires_at=now()-interval '1 second' "
    f"WHERE token_sha256='{token_hash}' AND expires_at > now() RETURNING 1) "
    "SELECT count(*) FROM changed;"
)
result = subprocess.run(postgres_command(), input=statement, text=True, capture_output=True, timeout=6)
assert result.returncode == 0 and result.stdout.strip() == "1", "Expected one active QA session"
