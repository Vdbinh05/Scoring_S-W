"""Check requirements of the local full-stack API and worker as their runtime user."""

import os

from app.config import get_settings

from services.scoring.chart_ocr_runtime import ready_chart_ocr

if __name__ == "__main__":
    cfg = get_settings()
    runtime = ready_chart_ocr(cfg.chart_tesseract_path, cfg.chart_tessdata_dir)
    if runtime is None:
        raise SystemExit("Chart OCR is unavailable. Check FFmpeg, Tesseract and the pinned English model.")
    if not cfg.private_storage_dir.is_dir() or not os.access(cfg.private_storage_dir, os.R_OK | os.W_OK | os.X_OK):
        raise SystemExit("The private media volume must be readable and writable by the application user.")
    print(f"Chart OCR ready ({runtime.version}). Private media volume accessible.")
