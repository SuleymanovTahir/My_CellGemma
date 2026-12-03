from __future__ import annotations

import gzip
import tempfile
import unittest
from pathlib import Path

from cellgemma_local_core import safe_original_name, validate_10x_files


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

    def test_safe_filename_removes_parent_directories(self):
        self.assertEqual(safe_original_name("../../private/matrix.mtx"), "matrix.mtx")
        self.assertNotIn("/", safe_original_name(r"C:\\temp\\matrix.mtx"))


if __name__ == "__main__":
    unittest.main()
