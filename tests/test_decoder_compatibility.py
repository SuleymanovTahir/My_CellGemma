from __future__ import annotations

import unittest

from cellgemma_decoder_compatibility import (
    DECODER_REGISTRY,
    assess_decoder_compatibility,
    find_decoder_candidates,
)


def evidence(**overrides):
    base = {
        "reference_dataset_id": "tahoe",
        "source_accession": "GSE000001",
        "perturbation_type": "small_molecule",
        "assay_modality": "scrna_seq",
        "cell_context": "cancer_cell_line",
        "cell_line": "A549",
        "pipeline_name": "documented-pipeline",
        "pipeline_version": "1.0",
        "gene_identifier_namespace": "HGNC symbols",
        "preprocessing": {
            "raw_counts": True,
            "pseudobulk": True,
            "protein_coding_only": True,
            "library_size_normalized": True,
            "log1p": True,
        },
    }
    base.update(overrides)
    return base


def review(**overrides):
    base = {
        "reviewer": "Independent reviewer",
        "reviewed_at": "2026-12-03",
        "evidence_reference": "local://review-report",
        "preprocessing_sha256": "a" * 64,
        "validation_report_sha256": "b" * 64,
        "matched_dataset_accession": "GSE000001",
        "independent_heldout_validation": True,
        "independent_validation_pairs": 3,
    }
    base.update(overrides)
    return base


class DecoderCompatibilityTests(unittest.TestCase):
    def test_registry_contains_thirteen_decoder_profiles(self):
        self.assertEqual(set(DECODER_REGISTRY), {
            "tahoe", "emeraldbay", "sciplex", "l1000",
            "hepg2", "jurkat", "k562", "rpe1", "vcc",
            "norman", "parse", "dong", "tisch",
        })

    def test_cancer_label_alone_does_not_select_any_decoder(self):
        self.assertEqual(find_decoder_candidates(
            perturbation_type="small_molecule",
            assay_modality="scrna_seq",
            cell_context="",
        ), [])

    def test_single_cell_drug_screen_returns_candidates_not_approval(self):
        results = find_decoder_candidates(
            perturbation_type="small_molecule",
            assay_modality="scrna_seq",
            cell_context="cancer_cell_line",
            cell_line="A549",
        )
        self.assertEqual({row["key"] for row in results}, {"tahoe", "emeraldbay", "sciplex"})
        self.assertTrue(all(row["status"] == "candidate_requires_review" for row in results))

    def test_bulk_l1000_is_not_a_single_cell_candidate(self):
        results = find_decoder_candidates(
            perturbation_type="small_molecule",
            assay_modality="scrna_seq",
            cell_context="cancer_cell_line",
            cell_line="A549",
        )
        self.assertNotIn("l1000", {row["key"] for row in results})

    def test_l1000_candidate_requires_bulk_assay(self):
        results = find_decoder_candidates(
            perturbation_type="small_molecule",
            assay_modality="bulk_l1000",
            cell_context="cancer_cell_line",
        )
        self.assertEqual({row["key"] for row in results}, {"l1000"})

    def test_k562_crispri_is_distinguished_from_drug_screen(self):
        correct = find_decoder_candidates(
            perturbation_type="crispri", assay_modality="scrna_seq",
            cell_context="cell_line", cell_line="K562",
        )
        self.assertEqual({row["key"] for row in correct}, {"k562"})
        wrong = find_decoder_candidates(
            perturbation_type="small_molecule", assay_modality="scrna_seq",
            cell_context="cell_line", cell_line="K562",
        )
        self.assertEqual(wrong, [])

    def test_patient_tumour_drug_has_no_automatic_pretrained_match(self):
        results = find_decoder_candidates(
            perturbation_type="small_molecule", assay_modality="scrna_seq",
            cell_context="patient_tumor",
        )
        self.assertEqual(results, [])

    def test_missing_evidence_blocks_selection(self):
        result = assess_decoder_compatibility({})
        self.assertEqual(result["status"], "blocked_missing_evidence")
        self.assertIsNone(result["decoder_name"])
        self.assertFalse(result["can_reconstruct"])

    def test_l1000_is_not_accepted_for_single_cell_assay(self):
        result = assess_decoder_compatibility(evidence(
            reference_dataset_id="l1000", assay_modality="scrna_seq",
        ))
        self.assertEqual(result["status"], "blocked_context_mismatch")
        self.assertFalse(result["can_reconstruct"])

    def test_unconfirmed_preprocessing_blocks_matching_dataset(self):
        data = evidence()
        data["preprocessing"]["protein_coding_only"] = False
        result = assess_decoder_compatibility(data)
        self.assertEqual(result["status"], "blocked_preprocessing")
        self.assertFalse(result["can_reconstruct"])

    def test_matching_metadata_is_only_candidate_without_external_review(self):
        result = assess_decoder_compatibility(evidence())
        self.assertEqual(result["status"], "candidate_requires_review")
        self.assertEqual(result["decoder_name"], "tahoe")
        self.assertFalse(result["can_reconstruct"])

    def test_complete_review_record_still_does_not_enable_reconstruction(self):
        result = assess_decoder_compatibility(evidence(), review())
        self.assertEqual(result["status"], "review_recorded_pending_runtime_validation")
        self.assertFalse(result["can_reconstruct"])
        self.assertIn("decoder_reconstruction_parity", result["missing_evidence"])

    def test_review_for_different_accession_is_rejected(self):
        result = assess_decoder_compatibility(
            evidence(), review(matched_dataset_accession="GSE-DIFFERENT"),
        )
        self.assertEqual(result["status"], "candidate_requires_review")
        self.assertFalse(result["can_reconstruct"])

    def test_review_requires_held_out_validation(self):
        result = assess_decoder_compatibility(
            evidence(), review(independent_heldout_validation=False),
        )
        self.assertEqual(result["status"], "candidate_requires_review")
        self.assertFalse(result["can_reconstruct"])


if __name__ == "__main__":
    unittest.main()
