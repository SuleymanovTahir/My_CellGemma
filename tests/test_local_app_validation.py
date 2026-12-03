from __future__ import annotations

import gzip
import tempfile
import unittest
from pathlib import Path

from cellgemma_local_core import (
    safe_original_name,
    validate_10x_files,
    validations_are_current,
    canonical_result_fingerprint,
)


class TenXValidationTests(unittest.TestCase):
    def write_fixture(self, root: Path, *, negative: bool = False, compressed: bool = False):
        suffix = ".mtx.gz" if compressed else ".mtx"
        matrix = root / f"matrix{suffix}"
        content = (
            "%%MatrixMarket matrix coordinate integer general\n"
            "% small CI fixture\n"
            "3 2 3\n"
            f"1 1 {'-1' if negative else '1'}\n"
            "2 1 2\n"
            "3 2 1\n"
        )
        if compressed:
            with gzip.open(matrix, "wt", encoding="utf-8") as handle:
                handle.write(content)
        else:
            matrix.write_text(content, encoding="utf-8")

        features = root / "features.tsv"
        features.write_text(
            "ENSG000001\tGENE1\tGene Expression\n"
            "ENSG000002\tGENE2\tGene Expression\n"
            "ENSG000003\tGENE3\tGene Expression\n",
            encoding="utf-8",
        )
        barcodes = root / "barcodes.tsv"
        barcodes.write_text("CELL_A\nCELL_B\n", encoding="utf-8")
        return matrix, features, barcodes

    def test_valid_10x_bundle(self):
        with tempfile.TemporaryDirectory() as temp:
            files = self.write_fixture(Path(temp))
            result = validate_10x_files(*files)
        self.assertEqual(result["cells"], 2)
        self.assertEqual(result["genes_or_features"], 3)
        self.assertEqual(result["nonzero_entries"], 3)
        self.assertEqual(result["feature_types"], ["Gene Expression"])
        self.assertEqual(result["matrix_stream_check"], "passed")

    def test_valid_gzip_matrix(self):
        with tempfile.TemporaryDirectory() as temp:
            files = self.write_fixture(Path(temp), compressed=True)
            result = validate_10x_files(*files)
        self.assertEqual(result["cells"], 2)

    def test_rejects_dimension_mismatch(self):
        with tempfile.TemporaryDirectory() as temp:
            matrix, features, barcodes = self.write_fixture(Path(temp))
            features.write_text("GENE1\tGene 1\nGENE2\tGene 2\n", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "не совпадает"):
                validate_10x_files(matrix, features, barcodes)

    def test_rejects_negative_values(self):
        with tempfile.TemporaryDirectory() as temp:
            files = self.write_fixture(Path(temp), negative=True)
            with self.assertRaisesRegex(ValueError, "отрицательное"):
                validate_10x_files(*files)

    def test_rejects_mixed_10x_modalities(self):
        with tempfile.TemporaryDirectory() as temp:
            matrix, features, barcodes = self.write_fixture(Path(temp))
            features.write_text(
                "ENSG000001\tGENE1\tGene Expression\n"
                "ADT001\tCD3\tAntibody Capture\n"
                "ENSG000003\tGENE3\tGene Expression\n",
                encoding="utf-8",
            )
            with self.assertRaisesRegex(ValueError, "не только Gene Expression"):
                validate_10x_files(matrix, features, barcodes)


    def test_rejects_duplicate_matrix_coordinates(self):
        with tempfile.TemporaryDirectory() as temp:
            matrix, features, barcodes = self.write_fixture(Path(temp))
            matrix.write_text(
                "%%MatrixMarket matrix coordinate integer general\n"
                "3 2 2\n1 1 1\n1 1 2\n",
                encoding="utf-8",
            )
            with self.assertRaisesRegex(ValueError, "повторяется координата"):
                validate_10x_files(matrix, features, barcodes)

    def test_rejects_fractional_real_values_when_raw_counts_are_declared(self):
        with tempfile.TemporaryDirectory() as temp:
            matrix, features, barcodes = self.write_fixture(Path(temp))
            matrix.write_text(
                "%%MatrixMarket matrix coordinate real general\n"
                "3 2 1\n1 1 1.5\n",
                encoding="utf-8",
            )
            with self.assertRaisesRegex(ValueError, "дробные значения"):
                validate_10x_files(
                    matrix, features, barcodes, matrix_scale="raw_umi_counts"
                )

    def test_rejects_same_column_for_barcode_and_cell_type(self):
        with self.assertRaisesRegex(ValueError, "должны отличаться"):
            from cellgemma_local_core import validate_cell_annotations
            validate_cell_annotations(
                b"barcode\nCELL_A\n",
                "annotations.csv",
                "barcode",
                "barcode",
                ["CELL_A"],
            )

    def test_rejects_fractional_value_in_integer_matrix(self):
        with tempfile.TemporaryDirectory() as temp:
            matrix, features, barcodes = self.write_fixture(Path(temp))
            matrix.write_text(
                "%%MatrixMarket matrix coordinate integer general\n"
                "3 2 1\n1 1 1.5\n",
                encoding="utf-8",
            )
            with self.assertRaisesRegex(ValueError, "нецелое"):
                validate_10x_files(matrix, features, barcodes)

    def test_result_fingerprint_changes_when_result_changes(self):
        metadata = {"model": "fixture", "revision": "abc"}
        model_rows = [{"gene": "MDM2", "sign": "-", "rank": 1}]
        decoder_rows = [{"gene": "MDM2", "source": "1.45", "predicted": "1.30"}]
        original = canonical_result_fingerprint(metadata, model_rows, decoder_rows)
        changed = canonical_result_fingerprint(
            metadata, model_rows, [{"gene": "MDM2", "source": "1.45", "predicted": "1.31"}]
        )
        self.assertNotEqual(original, changed)

    def test_validations_fail_closed_for_missing_or_unverified_records(self):
        result_hash = "a" * 64
        records = []
        for kind in ("parser_consistency", "decoder_consistency"):
            for round_number in (1, 2):
                records.append({
                    "validation_kind": kind,
                    "validation_round": round_number,
                    "status": "passed",
                    "validator_version": f"{kind}-{round_number}",
                    "checks": {
                        "independent": True,
                        "result_sha256": result_hash,
                        "validator_sha256": str(round_number) * 64,
                    },
                    "discrepancies": [],
                })
        self.assertTrue(validations_are_current(records, result_hash))
        self.assertFalse(validations_are_current(records[:3], result_hash))
        records[0]["discrepancies"] = [{"field": "gene_count"}]
        self.assertFalse(validations_are_current(records, result_hash))
        records[0]["discrepancies"] = []
        records[0]["checks"]["result_sha256"] = "b" * 64
        self.assertFalse(validations_are_current(records, result_hash))

    def test_safe_filename_removes_parent_directories(self):
        self.assertEqual(safe_original_name("../../private/matrix.mtx"), "matrix.mtx")
        self.assertNotIn("/", safe_original_name(r"C:\\temp\\matrix.mtx"))


if __name__ == "__main__":
    unittest.main()
