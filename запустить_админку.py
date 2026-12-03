#!/usr/bin/env python3
"""Start the password-free CellGemma admin UI on loopback only."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
APP = ROOT / "cellgemma_local_app.py"


def main() -> int:
    if not APP.is_file():
        raise SystemExit(f"Файл приложения не найден: {APP}")
    streamlit = shutil.which("streamlit")
    if streamlit:
        command = [streamlit, "run", str(APP)]
    else:
        command = [sys.executable, "-m", "streamlit", "run", str(APP)]

    port_text = os.getenv("CELLGEMMA_ADMIN_PORT", "8501")
    try:
        port = int(port_text)
    except ValueError as exc:
        raise SystemExit("CELLGEMMA_ADMIN_PORT должен быть числом.") from exc
    if not 1024 <= port <= 65535:
        raise SystemExit("CELLGEMMA_ADMIN_PORT должен быть в диапазоне 1024–65535.")

    command.extend(
        [
            "--server.address=127.0.0.1",
            f"--server.port={port}",
            "--server.headless=false",
            "--server.enableCORS=true",
            "--server.enableXsrfProtection=true",
            "--server.maxUploadSize=2048",
        ]
    )
    print(f"CellGemma admin: http://127.0.0.1:{port}")
    print("Доступ только с этого компьютера. Не меняй server.address на 0.0.0.0.")
    return subprocess.call(command, cwd=ROOT)


if __name__ == "__main__":
    raise SystemExit(main())
