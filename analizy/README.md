# Локальная папка analizy

Все пользовательские файлы и отчёты остаются только на компьютере. Содержимое input/, output/ и manifest.local.json исключено из Git.

## Папки
- input/ — лабораторные PDF/DOCX/XLSX и transcriptomic files (.h5ad либо полный 10x matrix.mtx + features.tsv + barcodes.tsv). Можно разделить на clinical/ и transcriptomics/.
- output/ — локальный inventory, извлечённый текст и readiness report.
- manifest.example.json — шаблон metadata. Скопируйте его в manifest.local.json и заполните только подтверждёнными сведениями лаборатории.

## Быстрый запуск из корня репозитория
```bash
python -m pip install -r requirements-intake.txt
python scripts/prepare_analyses.py
```
Скрипты: инвентаризируют файлы, извлекают текст из текстовых документов и проверяют metadata. Они не запускают CellGemma и не интерпретируют медицинские результаты. Для отдельного шага используйте scripts/inspect_analyses.py, scripts/extract_clinical_documents.py и scripts/check_cellgemma_ready.py.

## Ограничения
CellGemma получает Source top-1000 gene expression profile и dataset-specific Mean Global prediction, затем выдаёт ranked +GENE/-GENE residuals. ExpressionDecoder конкретного датасета восстанавливает численные значения. Для small molecule нужны название вещества, SMILES и лабораторная in-vitro концентрация. Смотрите docs/AI_CHAT_CONTEXT_RU.md.

CBC/лейкоформула, мазок, FISH, кариотип, иммунофенотипирование, TP53 и BCR::ABL p190/p210 — клинические документы, а не прямой gene-expression input. PDF не заменяет scRNA-seq matrix.

Не вводите клиническую дозу вместо лабораторной концентрации. Не используйте CellGemma для выбора/ранжирования химиотерапии, изменения дозы или оценки пользы для пациента. Не задерживайте лечение ради проекта. Не заказывайте инвазивное исследование специально для модели без медицинского обоснования от лечащей команды.

Текущий комплект — локальный intake/preflight. Он намеренно блокирует inference, пока не доказаны assay/cell context/normalization и совместимость decoder. Даже пройденная проверка metadata не является биологической или клинической валидацией.
