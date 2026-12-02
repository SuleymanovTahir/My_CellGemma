#!/usr/bin/env python3
"""Strict metadata gate only. Does not preprocess/run CellGemma or rank drugs."""
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
IN_DIR = ROOT / "analizy" / "input"
MANIFEST = ROOT / "analizy" / "manifest.local.json"
OUT_DIR = ROOT / "analizy" / "output"
DECODERS = {
    "small_molecule": {"tahoe", "emeraldbay", "sciplex", "l1000"},
    "genetic": {"nadig/replogle", "vcc", "norman"},
    "cytokine": {"parse", "dong"},
    "clinical": {"tisch"},
}


def safe_file(value):
    p = (IN_DIR / str(value)).resolve()
    return IN_DIR.resolve() in p.parents and p.is_file()


def main():
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    checks = []
    def add(name, ok, detail):
        checks.append({"check": name, "ok": bool(ok), "detail": detail})
    try:
        data = json.loads(MANIFEST.read_text(encoding="utf-8"))
        add("manifest", isinstance(data, dict), "Manifest read.")
    except Exception as exc:
        data = {}
        add("manifest", False, f"Copy manifest.example.json to manifest.local.json and fill confirmed metadata. {exc}")
    if data:
        file_ok = data.get("input_format") == "h5ad" and safe_file(data.get("input_file", ""))
        add("expression_file", file_ok, "Existing H5AD inside analizy/input." if file_ok else "This preflight currently expects an H5AD file inside analizy/input.")
        if file_ok:
            try:
                import anndata as ad
                obj = ad.read_h5ad(IN_DIR / data["input_file"], backed="r")
                layer = data.get("matrix_layer")
                layer_ok = layer == "X" or layer in obj.layers.keys()
                add("matrix_layer", layer_ok, f"Requested layer={layer}; available={list(obj.layers.keys())}. Confirm raw UMI with lab.")
                obs = list(map(str, obj.obs.columns))
                sel = data.get("cell_selection") or {}
                add("cell_selection", sel.get("obs_column") in obs and bool(sel.get("obs_value")), f"Available obs columns: {obs}")
                obj.file.close()
            except Exception as exc:
                add("h5ad_metadata", False, f"{type(exc).__name__}: {exc}")
        add("raw_umi_counts", data.get("matrix_is_raw_umi_counts") is True, "Explicit laboratory confirmation required; layer name is not proof.")
        add("species", str(data.get("species", "")).lower() in {"homo sapiens", "human"}, "Confirm human sample.")
        add("gene_ids", data.get("gene_id_type") in {"hgnc_symbol", "ensembl_with_mapping_file"}, "Use HGNC symbols or validated Ensembl-to-HGNC mapping.")
        add("gene_annotation", safe_file(data.get("gene_annotation_file", "")), "Provide gene annotation/mapping required by matched preprocessing.")
        prep = data.get("preprocessing") == "cellgemma_dataset_matched_pseudobulk" and bool(data.get("preprocessing_protocol_reference")) and isinstance(data.get("micro_pseudobulk_k"), int) and data.get("micro_pseudobulk_k", 0) > 0 and isinstance(data.get("target_library_size"), (int, float)) and data.get("target_library_size", 0) > 0
        add("preprocessing", prep, "Confirm matching micro-pseudobulk k, target depth and log1p protocol from a matched dataset. This script does not preprocess.")
        kind = data.get("perturbation_type", "small_molecule")
        decoder = str(data.get("decoder_dataset", "")).lower()
        add("decoder", decoder in DECODERS.get(kind, set()), "Select a supported decoder family only after assay/context match is established.")
        compat = data.get("decoder_compatibility") or {}
        flags = ("assay_match", "cell_context_match", "normalization_match", "validated_on_matched_data")
        add("decoder_compatibility", all(compat.get(k) is True for k in flags), "Each compatibility flag needs evidence; do not set by assumption.")
        if kind == "small_molecule":
            p = data.get("perturbation") or {}
            ok = bool(p.get("name") and p.get("smiles") and p.get("concentration") is not None and p.get("concentration_unit") and p.get("concentration_semantics") == "in_vitro_experimental_concentration")
            add("drug_metadata", ok, "Requires compound name, SMILES and experimental in-vitro concentration. Never use prescribed patient dose.")
    ready = bool(checks) and all(x["ok"] for x in checks)
    report = {
        "status": "PREFLIGHT_FIELDS_COMPLETE_REQUIRES_HUMAN_RESEARCH_REVIEW" if ready else "BLOCKED_MISSING_OR_UNVERIFIED_METADATA",
        "checks": checks, "inference_run": False, "clinical_recommendation_generated": False,
        "warning": "Metadata gate only: no preprocessing, inference, biological validation or treatment selection."
    }
    output = OUT_DIR / "cellgemma_readiness.json"
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(report["status"])
    for x in checks:
        print(f"{'OK' if x['ok'] else 'BLOCK'} | {x['check']} | {x['detail']}")
    print(f"Report: {output}")
    return 0 if ready else 2


if __name__ == "__main__":
    raise SystemExit(main())
