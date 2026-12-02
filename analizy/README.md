# Локальная папка analizy

Все пользовательские файлы и отчёты остаются только на компьютере. Содержимое `input/`, `output/` и `manifest.local.json` исключено из Git.

## Папки
- `input/clinical/` — медицинские PDF/DOCX/XLSX/CSV/TXT для отдельного AI-разбора.
- `input/transcriptomics/` — scRNA-seq: `.h5ad` либо полный 10x набор `matrix.mtx`, `features.tsv`, `barcodes.tsv` и metadata.
- `output/` — локальная инвентаризация, извлечённый текст и readiness report.
- `manifest.example.json` — шаблон metadata. Скопируйте его в `manifest.local.json` и заполняйте только подтверждёнными сведениями лаборатории.

## Быстрый запуск

Полная пошаговая инструкция для Mac находится в [docs/LAUNCH_RU.md](../docs/LAUNCH_RU.md).

Из корня репозитория:

```bash
cd ~/cellgemma-m4
git switch cellgemma-local-m4
git pull --ff-only origin cellgemma-local-m4
if [ ! -d .venv ]; then python3 -m venv .venv; fi
source .venv/bin/activate
python -m pip install -r requirements-intake.txt
mkdir -p analizy/input/clinical analizy/input/transcriptomics analizy/output
python scripts/prepare_analyses.py
```

Положите документы и transcriptomic-файлы в соответствующие подпапки до запуска скрипта.

## Отчёты

Открыть папку: `open analizy/output`.

- `intake_report.md/json` — инвентаризация;
- `clinical_documents_for_ai.txt` — извлечённый текст поддерживаемых документов;
- `cellgemma_readiness.json` — проверка metadata.

Скрипты инвентаризируют файлы, читают metadata H5AD, извлекают текст из поддерживаемых текстовых документов и проверяют поля. Они не запускают CellGemma и не интерпретируют клинические результаты. Сканированные PDF и изображения не распознаются автоматически.

## Важно о CellGemma

CellGemma получает Source top-1000 gene-expression profile и dataset-specific Mean Global prediction, затем выдаёт ранжированные `+GENE/-GENE` residual tokens. Отдельный dataset-specific ExpressionDecoder реконструирует численные значения. Для small-molecule prompt нужны название вещества, SMILES и лабораторная in-vitro концентрация.

CBC/лейкоформула, мазок, FISH, кариотип, иммунофенотипирование, TP53, BCR::ABL p190/p210, морфология и трепанобиопсия — клинические документы, но не прямой gene-expression input. PDF с заключением не заменяет scRNA-seq matrix.

Текущий preflight ожидает H5AD для проверки manifest. Полный 10x набор пока только учитывается в инвентаризации; автоматическое преобразование 10x в H5AD не реализовано.

Текущий комплект — локальный intake/preflight. Он намеренно блокирует quantitative inference, пока не подтверждены assay/cell context/normalization и совместимость decoder. Даже пройденная проверка metadata не является биологической или клинической валидацией.

Не используйте CellGemma для выбора/ранжирования химиотерапии, изменения дозы или оценки клинической пользы для пациента. Не вводите клиническую дозу вместо лабораторной концентрации. Не задерживайте лечение ради проекта.
