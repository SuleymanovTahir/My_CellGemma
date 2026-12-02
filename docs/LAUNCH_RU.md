# Запуск CellGemma-проекта на Mac — пошаговая инструкция

Инструкция рассчитана на MacBook Air M4 и локальную копию репозитория в папке `~/cellgemma-m4`.

## 1. Открыть Terminal

Нажмите `Cmd + Space`, введите `Terminal` и нажмите Enter.

## 2. Перейти в папку проекта

Если проект уже находится в `~/cellgemma-m4`:

```bash
cd ~/cellgemma-m4
pwd
```

Команда `pwd` должна показать путь, заканчивающийся на `/cellgemma-m4`.

Если папки проекта ещё нет, клонируйте репозиторий:

```bash
cd ~
git clone https://github.com/SuleymanovTahir/- cellgemma-m4
cd ~/cellgemma-m4
git switch --track origin/cellgemma-local-m4
```

Не выполняйте повторный clone, если папка проекта уже существует.

## 3. Обновить проект из GitHub

Рабочая ветка `cellgemma-local-m4` синхронизируется с `main`. Выполните:

```bash
git switch cellgemma-local-m4
git pull --ff-only origin cellgemma-local-m4
```

Если Git сообщает о локальных незакоммиченных изменениях, не используйте `reset --hard` и не удаляйте файлы. Сначала проверьте `git status --short`.

## 4. Создать или активировать виртуальное окружение

Если папки `.venv` ещё нет, создайте её. Если она уже есть — команда пропустит создание:

```bash
if [ ! -d .venv ]; then python3 -m venv .venv; fi
source .venv/bin/activate
```

После активации в начале строки Terminal обычно появится `(.venv)`.

## 5. Установить зависимости для подготовки анализов

```bash
python -m pip install --upgrade pip
python -m pip install -r requirements-intake.txt
```

Эти пакеты нужны для локальной инвентаризации, чтения metadata H5AD и извлечения текста документов. Они не заменяют зависимости CellGemma/MLX из основного notebook workflow.

## 6. Подготовить локальные папки

```bash
mkdir -p analizy/input/clinical
mkdir -p analizy/input/transcriptomics
mkdir -p analizy/output
open analizy/input
```

В открывшееся окно Finder положите:
- в `clinical/` — медицинские PDF, DOCX, XLSX, CSV и текстовые документы;
- в `transcriptomics/` — `.h5ad` либо полный 10x-набор `matrix.mtx`, `features.tsv`, `barcodes.tsv` и metadata.

Не загружайте медицинские документы, идентификаторы пациента, матрицы экспрессии или локальные отчёты в GitHub. Эти входные файлы исключены из Git.

## 7. Запустить подготовку файлов

Из корня проекта, при активном `.venv`, выполните:

```bash
python scripts/prepare_analyses.py
```

Скрипт:
1. Инвентаризирует файлы в `analizy/input/`.
2. Считывает доступные metadata из `.h5ad`.
3. Извлекает текст из поддерживаемых текстовых PDF, DOCX, XLSX, CSV и TXT.
4. Проверяет заполненность manifest и исследовательские metadata.
5. Создаёт отчёты в `analizy/output/`.

Открыть папку с отчётами:

```bash
open analizy/output
```

Основные отчёты:
- `intake_report.md` и `intake_report.json` — какие файлы найдены;
- `clinical_documents_for_ai.txt` — извлечённый текст из поддерживаемых документов;
- `cellgemma_readiness.json` — какие поля и проверки ещё не подтверждены.

Сканированные PDF и изображения не проходят OCR: текст из них автоматически не извлекается. Оригиналы нужно просмотреть отдельно.

## 8. Настроить manifest для scRNA-seq, когда лаборатория передаст metadata

Скопируйте шаблон:

```bash
cp analizy/manifest.example.json analizy/manifest.local.json
open -e analizy/manifest.local.json
```

В TextEdit заполните только сведения, подтверждённые лабораторией: путь к файлу внутри `analizy/input/`, вид матрицы, слой, аннотацию генов, клеточную колонку, параметры preprocessing и сведения об assay.

Не угадывайте raw UMI counts, gene ID mapping, cell type labels, параметры micro-pseudobulk, library-size normalization или совместимость ExpressionDecoder. Если лаборатория не сообщила параметр, оставьте его пустым/`null`.

После заполнения выполните:

```bash
python scripts/check_cellgemma_ready.py
```

Текущий preflight проверяет metadata и ожидает H5AD. Он не конвертирует 10x Matrix Market в H5AD и не выполняет preprocessing.

## 9. Открыть исследовательский notebook CellGemma (отдельно от подготовки анализов)

Для ручного научного воспроизведения демонстрационного workflow:

```bash
jupyter lab docs/notebooks/cellgemma-inference-m4.ipynb
```

Это откроет JupyterLab в браузере. Запускайте ячейки вручную и проверяйте, какой dataset/decoder используются. Текущий notebook использует публичный Tahoe demo context; он не настроен на автоматический анализ файлов из `analizy/input/`.

Чтобы остановить JupyterLab, вернитесь в Terminal и нажмите `Ctrl + C`.

## 10. Выйти из виртуального окружения

```bash
deactivate
```

## Важные технические ограничения

- `python scripts/prepare_analyses.py` — это intake/preflight, а не CellGemma inference.
- Автоматическая матричная предобработка и применение персонального scRNA-seq к CellGemma пока не реализованы.
- Наличие `.h5ad` само по себе не доказывает совместимость assay, клеточного контекста, нормализации и decoder.
- `PREFLIGHT_FIELDS_COMPLETE_REQUIRES_HUMAN_RESEARCH_REVIEW` означает только, что поля metadata заполнены. Это не биологическая или клиническая валидация.
- CellGemma не выбирает и не ранжирует химиотерапию и не оценивает клиническую пользу препарата для конкретного пациента.
- Не используйте клиническую дозу вместо экспериментальной in-vitro концентрации.
- Не задерживайте и не меняйте назначенное лечение ради проекта.
