# CellGemma synthetic input fixtures

H5AD и полный 10x набор — два представления одной искусственной матрицы. 12 клеток (по 3 T_cell, B_cell, Monocyte, Epithelial_cell), 40 gene symbols. IDs SYNTH_GENE_* искусственные, не Ensembl.

- h5ad/SYNTH-CG-001.h5ad: X, cells × genes, тип клетки в obs.
- 10x/matrix.mtx: genes × cells; features.tsv и barcodes.tsv.
- 10x/cell_annotations.csv: barcode-to-cell_type.
- LAB_METADATA_FOR_UPLOAD.md: значения синтетической формы.
- fixture_manifest.json: dimensions, counts, checksums.
- mock_model_cases.json: две тестовые заглушки для проверки привязки к compound/SMILES/concentration; это НЕ ответы модели.

Тесты проверяют H5AD AnnData reader, эквивалентность X и 10x после транспонирования, annotation matching, MatrixMarket QC, checksums и отдельные fingerprints для разных mock conditions. Production inference остаётся выключен; не выдавать fixtures за биологические входы или результаты.
