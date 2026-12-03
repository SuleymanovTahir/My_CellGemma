"""Conservative matching for CellGemma's dataset-specific ExpressionDecoders.

A disease label is never sufficient to select a decoder. The public model
catalogue can shortlist candidates, but a shortlist is not permission to run
numerical reconstruction. Independent compatibility assessment is required.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date
import re
from typing import Any


@dataclass(frozen=True)
class DecoderProfile:
    key: str
    display_name: str
    dataset_group: str
    perturbation_type: str
    assay_modality: str
    cell_context: str
    allowed_cell_lines: tuple[str, ...] = ()
    description: str = ""


# Google lists ten training dataset groups. Nadig/Replogle is represented by
# four separate cell-line-specific configurations in the inference examples.
DECODER_REGISTRY: dict[str, DecoderProfile] = {
    "tahoe": DecoderProfile("tahoe", "Tahoe", "Tahoe-100M", "small_molecule", "scrna_seq", "cancer_cell_line",
        description="Одноклеточные химические скрининги на раковых клеточных линиях."),
    "emeraldbay": DecoderProfile("emeraldbay", "EmeraldBay", "EmeraldBay", "small_molecule", "scrna_seq", "cancer_cell_line",
        description="Одноклеточная фармакология раковых клеточных линий, включая таргетные и комбинированные воздействия."),
    "sciplex": DecoderProfile("sciplex", "SciPlex 3", "SciPlex 3", "small_molecule", "scrna_seq", "cancer_cell_line",
        allowed_cell_lines=("A549", "K562", "MCF7"),
        description="Одноклеточные химические скрининги; профиль включает линии A549, K562 и MCF7."),
    "l1000": DecoderProfile("l1000", "LINCS L1000", "LINCS L1000", "small_molecule", "bulk_l1000", "cancer_cell_line",
        description="Bulk-платформа L1000; это не декодер для обычного single-cell RNA-seq."),
    "hepg2": DecoderProfile("hepg2", "Nadig/Replogle · HepG2", "Nadig/Replogle", "crispri", "scrna_seq", "cell_line",
        allowed_cell_lines=("HepG2",), description="Single-cell CRISPRi Perturb-seq в клеточной линии HepG2."),
    "jurkat": DecoderProfile("jurkat", "Nadig/Replogle · Jurkat", "Nadig/Replogle", "crispri", "scrna_seq", "cell_line",
        allowed_cell_lines=("Jurkat",), description="Single-cell CRISPRi Perturb-seq в клеточной линии Jurkat."),
    "k562": DecoderProfile("k562", "Nadig/Replogle · K562", "Nadig/Replogle", "crispri", "scrna_seq", "cell_line",
        allowed_cell_lines=("K562",), description="Single-cell CRISPRi Perturb-seq в клеточной линии K562."),
    "rpe1": DecoderProfile("rpe1", "Nadig/Replogle · RPE1", "Nadig/Replogle", "crispri", "scrna_seq", "cell_line",
        allowed_cell_lines=("RPE1",), description="Single-cell CRISPRi Perturb-seq в клеточной линии RPE1."),
    "vcc": DecoderProfile("vcc", "Virtual Cell Challenge", "VCC", "crispr_knockdown", "scrna_seq",
        "human_embryonic_stem_cells", description="Single-cell CRISPR knockdown screens in human embryonic stem cells."),
    "norman": DecoderProfile("norman", "Norman", "Norman", "crispra", "scrna_seq", "cell_line",
        allowed_cell_lines=("K562",), description="Single-cell CRISPRa Perturb-seq in K562."),
    "parse": DecoderProfile("parse", "Parse 10M PBMC", "Parse 10M PBMC", "cytokine", "scrna_seq", "pbmc",
        description="Single-cell cytokine stimulation in donor peripheral blood mononuclear cells."),
    "dong": DecoderProfile("dong", "Dong PBMC", "Dong PBMC", "cytokine", "scrna_seq", "pbmc",
        description="Single-cell cytokine stimulation in PBMC subpopulations."),
    "tisch": DecoderProfile("tisch", "TISCH2", "TISCH2 clinical cohorts", "clinical_treatment", "scrna_seq", "patient_tumor",
        description="Клинические single-cell когорты микроокружения опухоли; не универсальный drug-screen decoder."),
}

_REQUIRED = (
    "reference_dataset_id", "source_accession", "perturbation_type",
    "assay_modality", "cell_context", "pipeline_name", "pipeline_version",
)
_SHA256 = re.compile(r"^[0-9a-f]{64}$")


def _result(status: str, message: str, *, decoder: str | None = None,
            missing: list[str] | None = None) -> dict[str, Any]:
    # This catalogue/gate never directly enables production reconstruction.
    return {
        "status": status,
        "decoder_name": decoder,
        "can_reconstruct": False,
        "message": message,
        "missing_evidence": missing or [],
    }


def list_decoder_profiles() -> list[dict[str, str]]:
    """Return a stable, UI-friendly decoder catalogue."""
    return [
        {
            "key": item.key,
            "display_name": item.display_name,
            "dataset_group": item.dataset_group,
            "perturbation_type": item.perturbation_type,
            "assay_modality": item.assay_modality,
            "cell_context": item.cell_context,
            "cell_lines": ", ".join(item.allowed_cell_lines) if item.allowed_cell_lines else "Не ограничено перечнем линий в профиле",
            "description": item.description,
        }
        for item in DECODER_REGISTRY.values()
    ]


def find_decoder_candidates(*, perturbation_type: str, assay_modality: str,
                            cell_context: str, cell_line: str | None = None) -> list[dict[str, str]]:
    """Filter candidate profiles; do not rank or approve by guessed similarity."""
    perturbation_type = str(perturbation_type or "").strip().lower()
    assay_modality = str(assay_modality or "").strip().lower()
    cell_context = str(cell_context or "").strip().lower()
    cell_line = str(cell_line or "").strip()
    if not all((perturbation_type, assay_modality, cell_context)):
        return []

    candidates = []
    for profile in DECODER_REGISTRY.values():
        if (profile.perturbation_type != perturbation_type
                or profile.assay_modality != assay_modality
                or profile.cell_context != cell_context):
            continue
        if profile.allowed_cell_lines and cell_line not in profile.allowed_cell_lines:
            continue
        candidates.append({
            "key": profile.key,
            "display_name": profile.display_name,
            "dataset_group": profile.dataset_group,
            "description": profile.description,
            "status": "candidate_requires_review",
        })
    return candidates


def assess_decoder_compatibility(evidence: dict[str, Any],
                                 review_record: dict[str, Any] | None = None) -> dict[str, Any]:
    """Fail-closed evidence gate; it never grants runtime reconstruction permission.

    A complete review record is an auditable attestation only. Its presence is
    not cryptographic verification of a report or independent scientific
    validation, so this function intentionally never sets can_reconstruct=True.
    """
    missing = [key for key in _REQUIRED if not str(evidence.get(key) or "").strip()]
    if missing:
        return _result(
            "blocked_missing_evidence",
            "Не хватает документированных сведений об источнике данных, воздействии, assay, клеточном контексте или pipeline. Декодер не выбран.",
            missing=missing,
        )

    key = str(evidence["reference_dataset_id"]).strip().lower()
    profile = DECODER_REGISTRY.get(key)
    if profile is None:
        return _result(
            "blocked_unknown_reference",
            "Источник не совпадает с известным набором с опубликованным ExpressionDecoder. Автоматический перенос запрещён.",
        )

    supplied = {
        "perturbation_type": str(evidence["perturbation_type"]).strip().lower(),
        "assay_modality": str(evidence["assay_modality"]).strip().lower(),
        "cell_context": str(evidence["cell_context"]).strip().lower(),
    }
    expected = {
        "perturbation_type": profile.perturbation_type,
        "assay_modality": profile.assay_modality,
        "cell_context": profile.cell_context,
    }
    mismatches = [
        f"{field}: передано {supplied[field]!r}, ожидается {expected[field]!r}"
        for field in expected if supplied[field] != expected[field]
    ]
    cell_line = str(evidence.get("cell_line") or "").strip()
    if profile.allowed_cell_lines and cell_line not in profile.allowed_cell_lines:
        mismatches.append(
            f"cell_line: передано {cell_line or 'не указано'!r}, ожидается одно из {', '.join(profile.allowed_cell_lines)}"
        )
    if mismatches:
        return _result(
            "blocked_context_mismatch",
            "Декодер не подходит по экспериментальному контексту: " + "; ".join(mismatches),
            decoder=key,
        )

    preprocessing = evidence.get("preprocessing") or {}
    required_steps = ("raw_counts", "pseudobulk", "protein_coding_only",
                      "library_size_normalized", "log1p")
    missing_steps = [step for step in required_steps if preprocessing.get(step) is not True]
    if missing_steps:
        return _result(
            "blocked_preprocessing",
            "Не подтверждены этапы preprocessing, описанные в CellGemma model card. Количественная реконструкция заблокирована.",
            decoder=key, missing=missing_steps,
        )
    if not str(evidence.get("gene_identifier_namespace") or "").strip():
        return _result(
            "blocked_missing_evidence",
            "Не указано пространство идентификаторов генов. Сопоставление с генами декодера не подтверждено.",
            decoder=key, missing=["gene_identifier_namespace"],
        )
    if not review_record:
        return _result(
            "candidate_requires_review",
            f"Предварительный кандидат: {profile.display_name}. Метаданные похожи на его экспериментальный контекст, но совместимость не доказана. Реконструкция заблокирована до независимой проверки.",
            decoder=key,
        )

    reviewer = str(review_record.get("reviewer") or "").strip()
    reviewed_at = str(review_record.get("reviewed_at") or "").strip()
    evidence_reference = str(review_record.get("evidence_reference") or "").strip()
    preprocessing_hash = str(review_record.get("preprocessing_sha256") or "").strip().lower()
    validation_hash = str(review_record.get("validation_report_sha256") or "").strip().lower()
    matched_accession = str(review_record.get("matched_dataset_accession") or "").strip()
    heldout = review_record.get("independent_heldout_validation") is True
    try:
        date.fromisoformat(reviewed_at)
        validation_pairs = int(review_record.get("independent_validation_pairs", 0))
    except (TypeError, ValueError):
        validation_pairs = 0
        reviewed_at = ""

    review_missing = []
    if not reviewer: review_missing.append("reviewer")
    if not reviewed_at: review_missing.append("reviewed_at (YYYY-MM-DD)")
    if not evidence_reference: review_missing.append("evidence_reference")
    if not _SHA256.fullmatch(preprocessing_hash): review_missing.append("preprocessing_sha256")
    if not _SHA256.fullmatch(validation_hash): review_missing.append("validation_report_sha256")
    if not matched_accession or matched_accession != str(evidence["source_accession"]).strip():
        review_missing.append("matched_dataset_accession (must equal source_accession)")
    if not heldout: review_missing.append("independent_heldout_validation")
    if validation_pairs < 1: review_missing.append("independent_validation_pairs")

    if review_missing:
        return _result(
            "candidate_requires_review",
            f"Предварительный кандидат: {profile.display_name}. Внешняя проверка не задокументирована полностью; реконструкция заблокирована.",
            decoder=key, missing=review_missing,
        )
    return _result(
        "review_recorded_pending_runtime_validation",
        f"Для {profile.display_name} внесена запись о внешней проверке для accession {evidence['source_accession']}. "
        "Наличие полей не проверяет научную корректность отчёта.",
        decoder=key,
        missing=["independent_report_signature_and_content_verification",
                 "runtime_preprocessing_parity", "decoder_reconstruction_parity"],
    )
