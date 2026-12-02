# Локальные входные файлы

Сюда загружайте файлы, только если готовы хранить их локально.

- clinical/: PDF, DOCX, XLSX и другие заключения для последующего отдельного AI-разбора.
- transcriptomics/: .h5ad или полный 10x набор matrix.mtx[.gz], features.tsv[.gz], barcodes.tsv[.gz] плюс cell metadata.

PDF/общие анализы не являются прямым входом CellGemma. Для модели нужен подготовленный gene-expression profile, метаданные клеток и совместимый ExpressionDecoder. Всё содержимое input/ исключено из Git.
