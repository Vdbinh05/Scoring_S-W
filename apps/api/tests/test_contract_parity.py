"""OpenAPI 3.1 contract parity, Alembic PostgreSQL DDL verification, and IELTS IP/source hygiene tests."""
from __future__ import annotations

import hashlib
import json
import subprocess
import sys
from typing import Any

import pytest
from app._paths import REPO_ROOT
from app.db import models as _models  # noqa: F401
from app.db.base import Base
from app.main import create_app

EXPECTED_CONTRACT_SHA256 = "64aab44dc8902ef3545fb23ecada86b5eec793dd109bed176046f4106b22c89e"


@pytest.mark.contract
def test_canonical_openapi_lock_and_validator_pass() -> None:
    openapi_path = REPO_ROOT / "packages" / "contracts" / "openapi.json"
    lock_path = REPO_ROOT / "packages" / "contracts" / "contract.lock"
    validate_script = REPO_ROOT / "packages" / "contracts" / "validate.py"

    actual_sha = hashlib.sha256(openapi_path.read_bytes()).hexdigest()
    lock_doc = json.loads(lock_path.read_text(encoding="utf-8"))
    assert actual_sha == EXPECTED_CONTRACT_SHA256
    assert lock_doc["sha256"] == EXPECTED_CONTRACT_SHA256

    proc = subprocess.run(
        [sys.executable, str(validate_script)],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        check=True,
    )
    out = json.loads(proc.stdout)
    assert out["status"] == "PASS"
    assert out["routes_verified"] == 10
    assert out["examples_verified"] == 30


@pytest.mark.contract
def test_fastapi_routes_and_status_codes_match_canonical_openapi() -> None:
    canonical_v1 = json.loads((REPO_ROOT / "packages" / "contracts" / "openapi.json").read_text(encoding="utf-8"))
    canonical_v2 = json.loads((REPO_ROOT / "packages" / "contracts" / "v2" / "openapi.json").read_text(encoding="utf-8"))
    app = create_app()
    generated: dict[str, Any] = app.openapi()

    v1_paths: dict[str, Any] = canonical_v1["paths"]
    v2_paths: dict[str, Any] = canonical_v2["paths"]
    generated_paths: dict[str, Any] = generated["paths"]

    gen_v1_paths = {p: obj for p, obj in generated_paths.items() if p.startswith("/api/v1/")}
    gen_v2_paths = {p: obj for p, obj in generated_paths.items() if p.startswith("/api/v2/")}

    # Exact 1:1 public route set parity for sw-api-v1, sw-api-v2, and zero undocumented stray paths
    assert set(gen_v1_paths.keys()) == set(v1_paths.keys())
    assert set(gen_v2_paths.keys()) == set(v2_paths.keys())
    assert set(generated_paths.keys()) == (set(v1_paths.keys()) | set(v2_paths.keys()))

    for canonical_paths in (v1_paths, v2_paths):
        for route_path, methods_obj in canonical_paths.items():
            gen_methods_obj = generated_paths[route_path]
            canon_methods = {m for m in methods_obj if m in {"get", "post", "put", "patch", "delete"}}
            gen_methods = {m for m in gen_methods_obj if m in {"get", "post", "put", "patch", "delete"}}
            assert gen_methods == canon_methods, f"Method mismatch on {route_path}"

            for method in canon_methods:
                canon_2xx = {code for code in methods_obj[method]["responses"] if code.startswith("2")}
                gen_2xx = {code for code in gen_methods_obj[method]["responses"] if code.startswith("2")}
                assert gen_2xx == canon_2xx, f"2xx status code mismatch on {method.upper()} {route_path}"


@pytest.mark.contract
def test_alembic_postgresql_offline_ddl_and_fk_indexes() -> None:
    proc = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head", "--sql"],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        check=True,
    )
    ddl = proc.stdout
    assert "BIGINT GENERATED ALWAYS AS IDENTITY" in ddl
    assert "TIMESTAMP WITH TIME ZONE" in ddl
    assert "NUMERIC(2, 1)" in ddl
    assert "overall_estimate >= 1.0 AND overall_estimate <= 9.0 AND mod(overall_estimate * 2, 1) = 0" in ddl
    assert "NOT (quality = 'calibrated' AND version_calibration IS NULL)" in ddl
    assert "WHERE state IN ('queued', 'deferred')" in ddl
    assert "ADD CONSTRAINT IF NOT EXISTS" not in ddl.upper()

    # Verify every ForeignKey in SQLAlchemy metadata is covered by an index or unique constraint
    for table in Base.metadata.tables.values():
        indexed_leading_cols: set[str] = set()
        for ix in table.indexes:
            cols = [c.name for c in ix.columns]
            if cols:
                indexed_leading_cols.add(cols[0])
        for fk in table.foreign_keys:
            col_name = fk.parent.name
            assert col_name in indexed_leading_cols, (
                f"Foreign key {table.name}.{col_name} is missing an explicit B-tree index!"
            )


@pytest.mark.contract
def test_sources_and_synthetic_dataset_hygiene() -> None:
    sources_md = (REPO_ROOT / "docs" / "lanes" / "be" / "sources.md").read_text(encoding="utf-8")
    assert "ielts-speaking-test-video-series" in sources_md
    assert "`format_example`" in sources_md

    ds = json.loads((REPO_ROOT / "datasets" / "synthetic_writing_task2.json").read_text(encoding="utf-8"))
    assert ds["synthetic_disclaimer"] == "synthetic_input; not an accuracy measurement"
    for item in ds["items"]:
        assert item["synthetic_label"] == "synthetic_input; not an accuracy measurement"
