# Проверка CellGemma и защита от смешивания условий

CellGemma не содержит встроенного независимого механизма, подтверждающего биологическую истинность собственного нового ответа. Она выдаёт ранжированный список +GENE/-GENE; числовую реконструкцию делает отдельный dataset-specific ExpressionDecoder.

Техническая проверка должна быть разделена на уровни:
1. Проверка H5AD/10x, barcode, gene IDs, matrix shape, конечных/неотрицательных counts и SHA-256.
2. Независимое повторение preprocessing, gene mapping, normalization, Source и Mean Global.
3. Сохранение model ID/revision, prompt и hash, точных drug/SMILES/concentration, sampling settings, seed, raw response, tokens и finish_reason. Независимый parser повторяет гены/знаки/ранги. finish_reason=length означает неполный ответ.
4. Проверка decoder compatibility с assay, cell context, preprocessing и normalization; независимое повторение numeric reconstruction и сверка по gene ID.

Биологическая точность проверяется только на независимых matched control/treated данных того же контекста и assay, желательно с репликатами. Можно заранее определить Pearson/Spearman, MAE/RMSE, sign agreement и precision/recall по top-DEGs. Без такого эталона нельзя указывать достоверную вероятность/уверенность или эффективность препарата.

Каждая комбинация препарат/концентрация должна иметь отдельные condition_id и run_id. Fingerprints должны включать dataset, selected cell type, exact compound, canonical SMILES, numeric concentration + unit, model/prompt/decoder revisions. Ответ записывается только в свой run; тест меняет только SMILES/concentration и проверяет, что fingerprint меняется.

Mock cases в этой папке — только программные заглушки, не результаты CellGemma, не лабораторные данные и не клинические дозы. Synthetic H5AD/10x проверяют чтение структуры, но не биологию.
