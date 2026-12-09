"""Local readiness and process environment for the pinned English chart OCR runtime."""
from __future__ import annotations

import hashlib
import os
import re
import shutil
import subprocess
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

_ENG_SHA256 = "7d4322bd2a7749724879683fc3912cb542f19906c83bcc1a52132556427170b2"
_ENG_SIZE = 4_113_088
_ALLOWED_ENV = frozenset({"PATH", "SYSTEMROOT", "SYSTEMDRIVE", "WINDIR", "TEMP", "TMP", "TMPDIR"})
_BLANK_PGM = b"P5\n80 40\n255\n" + bytes([255]) * 3200


def chart_process_env() -> dict[str, str]:
    return {
        **{key: value for key, value in os.environ.items() if key.upper() in _ALLOWED_ENV},
        "LC_ALL": "C",
        "OMP_THREAD_LIMIT": "1",
    }


@dataclass(frozen=True, slots=True)
class ChartOCRRuntime:
    executable: str
    tessdata_dir: str
    version: str


@lru_cache(maxsize=8)
def _check_runtime(
    executable: Path, traineddata: Path, ffmpeg: str, file_stamps: tuple[int, ...],
) -> ChartOCRRuntime | None:
    del ffmpeg, file_stamps
    try:
        with traineddata.open("rb") as model:
            if hashlib.sha256(model.read(_ENG_SIZE + 1)).hexdigest() != _ENG_SHA256:
                return None
        env = chart_process_env()
        version = subprocess.run(
            [str(executable), "--version"],
            capture_output=True, timeout=2, check=True, env=env,
        ).stdout.splitlines()
        if not version:
            return None
        version_line = version[0].decode("ascii", errors="replace")
        if not re.fullmatch(r"tesseract v?5\.[45]\.[0-9]+(?:\.[0-9]+)?", version_line):
            return None
        subprocess.run(
            [str(executable), "stdin", "stdout", "--tessdata-dir", str(traineddata.parent),
             "-l", "eng", "--oem", "1", "--psm", "7"],
            input=_BLANK_PGM, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            timeout=3, check=True, env=env,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return ChartOCRRuntime(str(executable), str(traineddata.parent), version_line)


def ready_chart_ocr(executable: Path | None, tessdata_dir: Path | None) -> ChartOCRRuntime | None:
    """Only a configured, runnable decoder/OCR pair and the pinned model are ready."""
    if not executable or not tessdata_dir or not executable.is_absolute() or not tessdata_dir.is_absolute():
        return None
    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg is None:
        return None
    try:
        executable = executable.resolve(strict=True)
        traineddata = (tessdata_dir / "eng.traineddata").resolve(strict=True)
        binary_stat = executable.stat()
        model_stat = traineddata.stat()
        if not executable.is_file() or not traineddata.is_file() or model_stat.st_size != _ENG_SIZE:
            return None
        return _check_runtime(executable, traineddata, ffmpeg, (
            binary_stat.st_mtime_ns, binary_stat.st_size, model_stat.st_mtime_ns, model_stat.st_size,
        ))
    except (OSError, RuntimeError):
        return None
