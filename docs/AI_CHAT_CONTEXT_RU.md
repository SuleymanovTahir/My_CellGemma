# CellGemma — контекст проекта для нового AI-чата

Перед работой обязательно прочитай:
1. `docs/USER_REQUIREMENTS_RU.md` — постоянные требования пользователя, список нужных данных и ожидаемые границы результатов;
2. этот файл — технический контекст проекта;
3. `AGENTS.md`, `docs/LAUNCH_RU.md`, `docs/CELLGEMMA_DATA_REQUEST_RU.md` и `docs/CELLGEMMA_OUTPUT_GUIDE_RU.md`.

Не начинай с нуля и не додумывай отсутствующие данные. Не спрашивай повторно о том, что уже зафиксировано в этих файлах.

## Пользовательские предпочтения
В обычном чате пользователь не хочет получать диагнозы, стадии, прогнозы, риск-классификации и пугающие/негативные интерпретации результатов матери. Общайся спокойно и нейтрально: объясняй назначение анализов, что уже есть/чего не хватает, помогай подготовить вопросы лечащей команде. Не сообщай диагноз или стадию, если пользователь сам прямо не попросил.
Если прямо просят сводку для врача — дай полную объективную сводку, включая значимые отклонения; сохрани значения, даты, единицы и референсы, разделяй факты и интерпретацию. Не скрывай от врача важные результаты и не выдумывай заключения.
Не выбирай и не ранжируй химиотерапию, не меняй дозы и не советуй задерживать лечение. Не предлагай новые инвазивные процедуры или секвенирование только ради CellGemma; сначала выясняй, какие данные уже существуют.

## Что CellGemma делает
CellGemma — специализированная неразговорная биологическая модель. Она принимает исходный профиль экспрессии генов (Source), средний dataset-specific профиль (Mean Global prediction) и описание perturbation. Выводит ранжированные токены +GENE / -GENE, то есть гипотезу о транскрипционных изменениях относительно среднего сдвига.
Затем отдельный dataset-specific ExpressionDecoder использует ранги генов и базовую экспрессию для реконструкции численных профилей экспрессии и LFC.
Модель не читает медицинские PDF и не предсказывает индивидуальный клинический ответ, ремиссию, выживаемость, переносимость или лучшую терапию. Экспрессия генов после воздействия не равна клинической пользе у пациента.

## Какие данные нужны
Главный вход — scRNA-seq: документированная raw UMI/count matrix (.h5ad либо полный 10x: matrix.mtx, features.tsv, barcodes.tsv), cell-level metadata, gene IDs, HGNC mapping/annotation, assay/platform, pipeline version, сведения о QC и normalization, описание control/untreated и cell-population labels.
Файл PDF с заключением не заменяет матрицу экспрессии. Название слоя counts само по себе не доказывает, что в нём raw UMI counts.
Отдельно собирать уже существующие медицинские документы (если они есть): CBC с лейкоформулой, мазок, проточную цитометрию, FISH, кариотип, молекулярные исследования, морфологию/биопсию и выписки. Это клинический контекст, а не прямые входы CellGemma; не просить проходить эти тесты специально ради проекта.
Для small-molecule prompt требуются Drug name, SMILES и экспериментальная in-vitro концентрация с единицами. Доза, назначенная человеку, никогда не подставляется вместо лабораторной концентрации. Для проверки/обучения декодера могут понадобиться matched control/perturbed profiles с известными экспериментальными условиями.
Подготовка должна соответствовать training dataset: gene mapping/protein-coding filtering, pseudobulk/micro-pseudobulk, dataset-specific library-depth normalization, log1p и корректное ранжирование top-1000. Нельзя самостоятельно угадывать параметры k и target depth или просто суммировать все клетки.

## Decoder compatibility
Публичные decoder datasets включают small molecules (tahoe, l1000, emeraldbay, sciplex), genetic/CRISPR (nadig/replogle, vcc, norman), cytokine/clinical cohort examples (parse, dong, tisch). Это названия обучающих датасетов, не универсальные декодеры по диагнозу или органу.
Decoder должен совпадать с assay, cell context и normalization. Tahoe нельзя автоматически применять к первичным клеткам пациента; K562 CRISPR decoder не универсален для образцов крови. Наличие TISCH clinical cohorts не доказывает применимость к конкретному заболеванию или человеку. При отсутствии подтверждённой совместимости количественную реконструкцию блокировать; для нового assay/context может понадобиться matched dataset и обучение/валидация нового decoder.

## Что не является прямым входом CellGemma
CBC/лейкоформула, мазок, иммунофенотипирование, FISH, кариотипирование, TP53, BCR::ABL p190/p210, морфология и трепанобиопсия — отдельные клинические документы. Они важны для обсуждения с врачом, но не заменяют gene-expression matrix и сами по себе не становятся Source.

## Локальная папка и команды
Все пользовательские файлы остаются на компьютере и игнорируются Git:
- analizy/input — PDF/DOCX/XLSX и transcriptomics (.h5ad либо полный 10x);
- analizy/output — локальный инвентарный отчёт, извлечённый текст и readiness report;
- analizy/manifest.example.json — шаблон; скопировать в manifest.local.json и заполнять только подтверждёнными сведениями.
Скрипты:
- scripts/inspect_analyses.py — инвентаризация файлов и чтение только metadata H5AD;
- scripts/extract_clinical_documents.py — извлечение текста из текстовых PDF, DOCX, XLSX, TXT/CSV; не OCR;
- scripts/check_cellgemma_ready.py — metadata gate, не запускает модель и не обрабатывает матрицу;
- scripts/prepare_analyses.py — запускает всё выше.
Полная пошаговая инструкция Terminal/Finder — docs/LAUNCH_RU.md. Краткий запуск на Mac из существующего клона:
```bash
cd ~/cellgemma-m4
git switch cellgemma-local-m4
git pull --ff-only origin cellgemma-local-m4
if [ ! -d .venv ]; then python3 -m venv .venv; fi
source .venv/bin/activate
python -m pip install -r requirements-intake.txt
mkdir -p analizy/input/clinical analizy/input/transcriptomics analizy/output
python scripts/prepare_analyses.py
open analizy/output
```
Если проект ещё не клонирован, см. docs/LAUNCH_RU.md. Отдельно для ручного демонстрационного notebook: `jupyter lab docs/notebooks/cellgemma-inference-m4.ipynb`. Это не запускает анализ пользовательских файлов.
Статус PREFLIGHT_FIELDS_COMPLETE_REQUIRES_HUMAN_RESEARCH_REVIEW означает только заполненные поля metadata, а не биологическую или клиническую валидацию. Текущий комплект не выполняет patient-sample inference.

## Техническое состояние
MacBook Air M4, 16 GB unified memory. Ранее проверялись MLX 0.32.5, mlx-lm 0.32.2, PyTorch 2.11.0/MPS. Для локального теста применялась сторонняя 4-bit конверсия bsisduck/cellgemma-e4b-mlx-4bit, основанная на google/cellgemma-e4b; это не официальный BF16 checkpoint и биологическая эквивалентность конверсии не подтверждена.
Tahoe decoder/controls использовались для демонстрации Panobinostat на публичной Tahoe control cell, не на образце пациента. Генерация 8192 токенов остановилась по лимиту (finish_reason=length), ответ неполный и имел повторы. Старые тестовые CSV/TXT результаты из results/ удалены. В results/ оставлены README и правила Git ignore; будущие generated results не коммитятся.

## Правила
1. Изучай реальные файлы и metadata; не угадывай counts, gene IDs, cell labels, assay и normalization.
2. Не запускай inference без подходящей матрицы, подтверждённого preprocessing и decoder compatibility.
3. Не подставляй клиническую дозу как лабораторную концентрацию.
4. Помечай generation по length limit как incomplete.
5. Не создавай оценку лекарства, treatment winner, response probability или терапевтическую рекомендацию.
6. Не коммить медицинские документы, персональные данные, manifest.local.json и generated reports.
7. Обычный чат — спокойный, нейтральный, без непрошенных диагнозов/стадий/плохих прогнозов; сводка для врача — полная и объективная.

## Официальные источники
- https://gemma.ai/models/cellgemma/inference/
- https://gemma.ai/models/cellgemma/model-card/
- https://huggingface.co/google/cellgemma-e4b
- https://storage.googleapis.com/deepmind-media/gemma/cellgemma-report.pdf
