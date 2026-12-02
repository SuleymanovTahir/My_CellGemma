#!/usr/bin/env python3
"""Run local inventory, document text extraction and CellGemma preflight."""
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for name in ("inspect_analyses.py", "extract_clinical_documents.py", "check_cellgemma_ready.py"):
    print(f"\n===== {name} =====", flush=True)
    result = subprocess.run([sys.executable, str(ROOT / "scripts" / name)], cwd=ROOT)
    if result.returncode == 2 and name == "check_cellgemma_ready.py":
        print("Preflight is blocked by missing/unverified research metadata. This is expected until lab metadata and decoder compatibility are confirmed.")
        continue
    if result.returncode:
        raise SystemExit(result.returncode)
print("\nLocal reports created. CellGemma inference was NOT run.")
