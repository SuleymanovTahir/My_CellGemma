#!/usr/bin/env python3
"""Inventory local files; read only H5AD metadata. No prediction or diagnosis."""
import json
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
IN_DIR = ROOT / "analizy" / "input"
OUT_DIR = ROOT / "analizy" / "output"


def inspect_h5ad(path):
    try:
        import anndata as ad
        obj = ad.read_h5ad(path, backed="r")
        result = {
            "status": "metadata_read",
            "cells": int(obj.n_obs),
            "features": int(obj.n_vars),
            "obs_columns": list(map(str, obj.obs.columns)),
            "var_columns": list(map(str, obj.var.columns)),
            "layers": list(obj.layers.keys()),
            "raw_slot_present": obj.raw is not None,
        }
        obj.file.close()
        result["warning"] = "Layer name does not prove raw UMI counts; confirm with lab."
        return result
    except ImportError:
        return {"status": "anndata_missing", "hint": "Install requirements-intake.txt"}
    except Exception as exc:
        return {"status": "read_error", "error": f"{type(exc).__name__}: {exc}"}


def main():
    IN_DIR.mkdir(parents=True, exist_ok=True)
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    files = sorted(p for p in IN_DIR.rglob("*") if p.is_file() and not p.name.startswith("."))
    rows, h5ad, clinical = [], [], []
    for p in files:
        name, suffix = p.name.lower(), p.suffix.lower()
        if suffix == ".h5ad":
            category = "possible_transcriptomics"
            h5ad.append({"file": str(p.relative_to(IN_DIR)), **inspect_h5ad(p)})
        elif suffix in {".mtx", ".h5"} or name.endswith((".mtx.gz", "features.tsv.gz", "genes.tsv.gz", "barcodes.tsv.gz")):
            category = "possible_transcriptomics_component"
        elif suffix in {".pdf", ".docx", ".xlsx", ".xls", ".jpg", ".jpeg", ".png", ".tif", ".tiff"}:
            category = "clinical_document_not_direct_cellgemma_input"
            clinical.append(str(p.relative_to(IN_DIR)))
        else:
            category = "other"
        rows.append({"file": str(p.relative_to(IN_DIR)), "bytes": p.stat().st_size, "category": category})
    tenx = []
    for folder in sorted({p.parent for p in files}):
        names = {x.name.lower() for x in folder.iterdir() if x.is_file()}
        matrix = bool({"matrix.mtx", "matrix.mtx.gz"} & names)
        features = bool({"features.tsv", "features.tsv.gz", "genes.tsv", "genes.tsv.gz"} & names)
        barcodes = bool({"barcodes.tsv", "barcodes.tsv.gz"} & names)
        if matrix:
            tenx.append({"folder": str(folder.relative_to(IN_DIR)), "matrix": matrix, "features": features, "barcodes": barcodes, "complete": matrix and features and barcodes})
    report = {
        "created_utc": datetime.now(timezone.utc).isoformat(),
        "file_count": len(files), "clinical_document_count": len(clinical),
        "files": rows, "h5ad_metadata": h5ad, "tenx_sets": tenx,
        "prediction_run": False, "treatment_recommendation_generated": False,
        "note": "Inventory only. Clinical documents are not direct CellGemma input; compatible expression data and decoder are required."
    }
    (OUT_DIR / "intake_report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    lines = ["# Инвентаризация analizy/input", f"Файлов: {len(files)}", f"Медицинских документов: {len(clinical)}", ""]
    lines += [f"- {r['file']} — {r['category']}" for r in rows] or ["Файлы пока не найдены."]
    lines += ["", "Это инвентаризация, а не интерпретация или прогноз CellGemma."]
    (OUT_DIR / "intake_report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"Найдено файлов: {len(files)}; отчёт: {OUT_DIR / 'intake_report.md'}")


if __name__ == "__main__":
    main()
