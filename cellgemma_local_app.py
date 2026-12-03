from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import uuid
from io import BytesIO
from pathlib import Path
from urllib.parse import urlparse

import pandas as pd
import psycopg
import streamlit as st
from docx import Document
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from dotenv import load_dotenv

from cellgemma_decoder_compatibility import find_decoder_candidates, list_decoder_profiles

from cellgemma_local_core import (
    inspect_h5ad,
    safe_original_name,
    sha256_file,
    validate_10x_files,
    validate_cell_annotations,
    canonical_result_fingerprint,
    validations_are_current,
)

ROOT = Path(__file__).resolve().parent
ENV_FILE = ROOT / ".env"
DATA_DIR = ROOT / "Мои_данные" / "2_Данные_о_клетках_scRNA-seq" / "web_uploads"
ARTIFACT_DIR = ROOT / "Мои_данные" / "3_Отчёты_программы"
REQUIRED_SCHEMA_VERSION = 6
MAX_SAMPLE_UPLOAD_BYTES = 512 * 1024 * 1024
MAX_SINGLE_UPLOAD_BYTES = 128 * 1024 * 1024


def local_db_connection() -> psycopg.Connection:
    """Connect only to loopback PostgreSQL. This UI never connects to Supabase."""
    load_dotenv(ENV_FILE, override=False)
    local_database_url = os.getenv("LOCAL_DATABASE_URL")
    if local_database_url:
        parsed = urlparse(local_database_url)
        if parsed.scheme not in {"postgres", "postgresql"} or parsed.hostname not in {"localhost", "127.0.0.1", "::1"}:
            raise RuntimeError("LOCAL_DATABASE_URL должен указывать только на PostgreSQL localhost.")
        return psycopg.connect(local_database_url, connect_timeout=8, row_factory=dict_row)

    local_keys = (
        "LOCAL_PGHOST", "LOCAL_PGPORT", "LOCAL_PGDATABASE", "LOCAL_PGUSER",
        "LOCAL_PGPASSWORD", "LOCAL_POSTGRES_PASSWORD",
    )
    has_explicit_local_parameters = any(os.getenv(key) for key in local_keys)
    database_url = os.getenv("DATABASE_URL")
    if database_url and not has_explicit_local_parameters:
        parsed = urlparse(database_url)
        if parsed.scheme not in {"postgres", "postgresql"} or parsed.hostname not in {"localhost", "127.0.0.1", "::1"}:
            raise RuntimeError(
                "Локальная админка разрешает только PostgreSQL localhost. "
                "Удалённый DATABASE_URL/Supabase не будет использован."
            )
        return psycopg.connect(database_url, connect_timeout=8, row_factory=dict_row)

    host = os.getenv("LOCAL_PGHOST") or os.getenv("PGHOST") or "localhost"
    if host not in {"localhost", "127.0.0.1", "::1"}:
        raise RuntimeError("LOCAL_PGHOST должен указывать на localhost / 127.0.0.1.")
    password = (
        os.getenv("LOCAL_PGPASSWORD")
        or os.getenv("LOCAL_POSTGRES_PASSWORD")
        or os.getenv("PGPASSWORD")
    )
    kwargs = {
        "host": host,
        "port": int(os.getenv("LOCAL_PGPORT", "5432")),
        "dbname": os.getenv("LOCAL_PGDATABASE", "cellgemma"),
        "user": os.getenv("LOCAL_PGUSER") or os.getenv("PGUSER", "cellgemma_app"),
        "connect_timeout": 8,
        "row_factory": dict_row,
        "application_name": "My_CellGemma local admin",
    }
    if password:
        kwargs["password"] = password
    return psycopg.connect(**kwargs)


def query_all(sql: str, params: tuple = ()) -> list[dict]:
    with local_db_connection() as conn:
        return conn.execute(sql, params).fetchall()


def query_one(sql: str, params: tuple = ()) -> dict | None:
    with local_db_connection() as conn:
        return conn.execute(sql, params).fetchone()


def execute(sql: str, params: tuple = ()) -> None:
    with local_db_connection() as conn:
        conn.execute(sql, params)


def audit_change(
    conn: psycopg.Connection,
    entity_type: str,
    entity_id: int,
    action: str,
    old_values: dict | None = None,
    new_values: dict | None = None,
) -> None:
    """Write an audit record in the same transaction as the administrative change."""
    conn.execute(
        """
        INSERT INTO cellgemma.admin_audit_log
            (entity_type, entity_id, action, old_values, new_values)
        VALUES (%s, %s, %s, %s, %s)
        """,
        (
            entity_type, entity_id, action,
            Jsonb(old_values) if old_values is not None else None,
            Jsonb(new_values) if new_values is not None else None,
        ),
    )


def require_local_only() -> None:
    address = st.get_option("server.address")
    if address not in {"127.0.0.1", "localhost", "::1"}:
        st.error(
            "Админка не запущена в локальном режиме. Для доступа без пароля "
            "она обязана слушать только 127.0.0.1, а не локальную сеть или интернет."
        )
        st.stop()


def schema_state() -> tuple[bool, int, str | None]:
    try:
        row = query_one(
            "SELECT COALESCE(MAX(version), 0) AS version FROM cellgemma.schema_migrations"
        )
        version = int(row["version"]) if row else 0
        return version >= REQUIRED_SCHEMA_VERSION, version, None
    except Exception as exc:
        return False, 0, f"{type(exc).__name__}: {exc}"


def show_db_setup_hint(error: str | None = None, version: int = 0) -> None:
    st.error("Не удалось подключить локальную админку к готовой базе CellGemma.")
    if error:
        st.code(error)
    st.markdown(
        "Сначала обнови проект, установи зависимости и примени миграции. "
        "Админка ожидает версию схемы **6**."
    )
    st.code(
        "cd ~/cellgemma-m4\n"
        "git pull --ff-only origin main\n"
        "source .venv/bin/activate\n"
        "python -m pip install -r requirements.txt\n"
        "python \"скрипты/создать_структуру_баз.py\" --only local",
        language="bash",
    )
    if version:
        st.caption(f"Сейчас в базе версия схемы {version}; требуется {REQUIRED_SCHEMA_VERSION}.")


def display_schema_warning() -> bool:
    ready, version, error = schema_state()
    if not ready:
        show_db_setup_hint(error, version)
        return False
    return True


def safe_storage_path(path_text: str) -> Path | None:
    candidate = Path(path_text).expanduser().resolve()
    root = DATA_DIR.resolve()
    try:
        candidate.relative_to(root)
    except ValueError:
        return None
    return candidate


def safe_artifact_path(path_text: str) -> Path | None:
    """Allow deleting only generated artifacts inside the dedicated reports folder."""
    candidate = Path(path_text).expanduser().resolve()
    root = ARTIFACT_DIR.resolve()
    try:
        candidate.relative_to(root)
    except ValueError:
        return None
    return candidate


def save_uploads(
    display_name: str,
    source_type: str,
    assets: list[tuple[str, str, bytes]],
    method_description: str,
    processing_description: str,
    control_available: bool,
    control_description: str,
    organism: str,
    tissue: str,
    matrix_scale: str,
    metadata: dict,
    cell_types: list[dict],
    warnings: list[str],
) -> int:
    """Persist files first, then commit their metadata; remove files on DB failure."""
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    folder = DATA_DIR / f"dataset_{uuid.uuid4().hex}"
    folder.mkdir(parents=True, exist_ok=False)
    saved_assets: list[dict] = []
    try:
        for role, original_name, content in assets:
            readable = safe_original_name(original_name)
            stored_name = f"{role}_{readable}"
            target = folder / stored_name
            target.write_bytes(content)
            saved_assets.append({
                "role": role,
                "original_name": readable,
                "path": str(target.resolve()),
                "size": len(content),
                "sha256": sha256_file(target),
            })

        manifest_hash = hashlib.sha256(
            "".join(asset["sha256"] for asset in saved_assets).encode("utf-8")
        ).hexdigest()
        main_path = next(
            (asset["path"] for asset in saved_assets if asset["role"] == "h5ad"),
            next((asset["path"] for asset in saved_assets if asset["role"] == "matrix_mtx"), None),
        )
        validation_status = "warning" if warnings or matrix_scale == "unknown" else "passed"
        metadata = {
            **metadata,
            "matrix_scale_selected_by_user": matrix_scale,
            "preflight_warnings": warnings,
            "intake_only": True,
            "inference_executed": False,
        }
        with local_db_connection() as conn:
            with conn.transaction():
                dataset_id = conn.execute(
                    """
                    INSERT INTO cellgemma.datasets (
                        dataset_key, display_name, source_type, local_file_path,
                        file_sha256, organism, tissue, cell_type, normalization_method,
                        control_reference, metadata, notes, method_description,
                        processing_description, control_sample_available,
                        control_sample_description, validation_status
                    )
                    VALUES (
                        %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
                        %s, %s, %s, %s, %s
                    )
                    RETURNING dataset_id
                    """,
                    (
                        uuid.uuid4().hex,
                        display_name.strip(),
                        source_type,
                        main_path,
                        manifest_hash,
                        organism.strip() or None,
                        tissue.strip() or None,
                        ", ".join(item["cell_type"] for item in cell_types) or None,
                        matrix_scale,
                        control_description.strip() if control_available else "Контрольный образец не предоставлен",
                        Jsonb(metadata),
                        "Загружено через локальную админку. Прогноз CellGemma не запускался.",
                        method_description.strip(),
                        processing_description.strip(),
                        control_available,
                        control_description.strip() if control_available else None,
                        validation_status,
                    ),
                ).fetchone()["dataset_id"]

                audit_change(
                    conn, "dataset", int(dataset_id), "create",
                    new_values={
                        "display_name": display_name.strip(),
                        "source_type": source_type,
                        "file_sha256": manifest_hash,
                        "matrix_scale": matrix_scale,
                    },
                )

                for asset in saved_assets:
                    conn.execute(
                        """
                        INSERT INTO cellgemma.dataset_assets (
                            dataset_id, asset_role, original_filename, stored_path,
                            sha256, size_bytes, validation_status, validation_details
                        )
                        VALUES (%s, %s, %s, %s, %s, %s, 'passed', %s)
                        """,
                        (
                            dataset_id, asset["role"], asset["original_name"],
                            asset["path"], asset["sha256"], asset["size"],
                            Jsonb({"checked": True}),
                        ),
                    )

                for item in cell_types:
                    conn.execute(
                        """
                        INSERT INTO cellgemma.dataset_cell_types
                            (dataset_id, cell_type, cell_count, annotation_source)
                        VALUES (%s, %s, %s, %s)
                        ON CONFLICT (dataset_id, cell_type)
                        DO UPDATE SET cell_count = EXCLUDED.cell_count,
                                      annotation_source = EXCLUDED.annotation_source
                        """,
                        (dataset_id, item["cell_type"], item.get("cell_count"), source_type),
                    )

                conn.execute(
                    """
                    INSERT INTO cellgemma.dataset_qc_checks
                        (dataset_id, check_name, status, details)
                    VALUES (%s, 'file_integrity', 'passed', %s),
                           (%s, 'cell_annotations', %s, %s),
                           (%s, 'biological_readiness', %s, %s)
                    """,
                    (
                        dataset_id, Jsonb({"asset_count": len(saved_assets), "files": saved_assets}),
                        dataset_id, "warning" if warnings else "passed",
                        Jsonb({"cell_type_count": len(cell_types), "warnings": warnings}),
                        dataset_id, "warning" if warnings or matrix_scale == "unknown" else "not_run",
                        Jsonb({
                            "reason": "File intake is not biological or decoder compatibility validation.",
                            "matrix_scale": matrix_scale,
                            "warnings": warnings,
                        }),
                    ),
                )
        return int(dataset_id)
    except Exception:
        shutil.rmtree(folder, ignore_errors=True)
        raise


def parse_upload_for_10x(
    matrix_file,
    features_file,
    barcodes_file,
    annotations_file,
    barcode_column: str,
    cell_type_column: str,
    matrix_scale: str = "unknown",
) -> tuple[dict, dict, list[dict], list[tuple[str, str, bytes]]]:
    with tempfile.TemporaryDirectory(prefix="cellgemma_10x_check_") as temp_dir:
        temp = Path(temp_dir)
        supplied = [
            ("matrix_mtx", matrix_file),
            ("features_tsv", features_file),
            ("barcodes_tsv", barcodes_file),
        ]
        paths = {}
        assets = []
        for role, upload in supplied:
            name = safe_original_name(upload.name)
            path = temp / name
            data = upload.getvalue()
            path.write_bytes(data)
            paths[role] = path
            assets.append((role, name, data))

        matrix_info = validate_10x_files(
            paths["matrix_mtx"], paths["features_tsv"], paths["barcodes_tsv"],
            matrix_scale=matrix_scale,
        )
        annotation_data = annotations_file.getvalue()
        annotation_info = validate_cell_annotations(
            annotation_data,
            annotations_file.name,
            barcode_column,
            cell_type_column,
            _read_barcodes(paths["barcodes_tsv"]),
        )
        assets.append(("cell_annotations", safe_original_name(annotations_file.name), annotation_data))
        return matrix_info, annotation_info, annotation_info["cell_types"], assets


def _read_barcodes(path: Path) -> list[str]:
    import gzip

    opener = gzip.open if path.name.lower().endswith(".gz") else open
    with opener(path, "rt", encoding="utf-8-sig") as handle:
        return [line.rstrip("\r\n").split("\t")[0].strip() for line in handle if line.strip()]


def page_overview() -> None:
    st.title("CellGemma")
    st.caption("Локальная рабочая панель · данные остаются на этом компьютере")
    st.info(
        "Админка работает без отдельного пароля, потому что доступна только через "
        "127.0.0.1. Не открывай её в локальную сеть или интернет."
    )
    if not display_schema_warning():
        return

    with st.spinner("Проверяю локальную базу..."):
        datasets = query_one("SELECT COUNT(*) AS n FROM cellgemma.datasets")["n"]
        batches = query_one("SELECT COUNT(*) AS n FROM cellgemma.analysis_batches")["n"]
        runs = query_one("SELECT COUNT(*) AS n FROM cellgemma.analysis_runs")["n"]
        completed = query_one(
            "SELECT COUNT(*) AS n FROM cellgemma.analysis_runs WHERE status = 'completed' AND is_complete"
        )["n"]
        tokens = query_one(
            "SELECT COALESCE(SUM(COALESCE(input_tokens, 0) + COALESCE(generated_tokens, 0)), 0) AS n "
            "FROM cellgemma.analysis_runs"
        )["n"]

    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Образцы", datasets)
    c2.metric("Пакеты сравнений", batches)
    c3.metric("Попытки запуска", runs)
    c4.metric("Полные запуски", completed)
    st.metric("Всего учтено токенов по сохранённым попыткам", f"{int(tokens):,}".replace(",", " "))

    st.subheader("Что доступно")
    left, right = st.columns(2)
    with left:
        st.markdown(
            "- **История и администрирование:** образцы, пакеты, препараты и попытки запуска.\n"
            "- **Загрузка данных:** один H5AD или комплект 10x с таблицей типов клеток.\n"
            "- **Проверка файлов:** состав, размеры, идентификаторы, barcode и контрольные суммы."
        )
    with right:
        st.markdown(
            "- **Сравнение:** только завершённые и независимо проверенные результаты.\n"
            "- **Токены:** отдельно по каждой попытке и по продолжениям.\n"
            "- **Экспорт:** редактируемый DOCX и CSV для врача/исследовательской команды."
        )

    st.warning(
        "Важно: production-запуск CellGemma пока не подключён к этой админке. "
        "Сейчас можно безопасно загрузить и проверить данные, вести историю и подготовить "
        "структуру. Кнопка реального прогноза останется заблокированной до появления "
        "проверенного inference-конвейера и повторной проверки результата."
    )
    st.subheader("Последние события")
    rows = query_all(
        """
        SELECT audit_id, entity_type, entity_id, action, old_values, new_values, occurred_at
        FROM cellgemma.admin_audit_log
        ORDER BY occurred_at DESC
        LIMIT 20
        """
    )
    if rows:
        st.dataframe(pd.DataFrame(rows), use_container_width=True, hide_index=True)
    else:
        st.caption("Записей аудита пока нет. Старые события модели хранятся отдельно в analysis_events.")


def page_upload() -> None:
    st.title("Загрузка образца и проверка данных")
    st.caption("Для каждого образца выбирается ровно один способ предоставления матрицы.")
    if not display_schema_warning():
        return

    display_name = st.text_input("Название образца / набора", placeholder="Например, Sample-001")
    source_mode = st.radio(
        "Как лаборатория передала данные?",
        ["Один файл H5AD", "Полный набор 10x"],
        horizontal=True,
    )
    assets: list[tuple[str, str, bytes]] = []
    metadata: dict = {}
    cell_types: list[dict] = []
    warnings: list[str] = []
    matrix_info = None

    if source_mode == "Один файл H5AD":
        h5ad_file = st.file_uploader("Файл H5AD", type=["h5ad"], key="upload_h5ad")
        cell_type_column = None
        h5ad_preview = None
        if h5ad_file is not None:
            with st.spinner("Читаю только техническую структуру H5AD..."):
                with tempfile.NamedTemporaryFile(suffix=".h5ad") as temp_file:
                    temp_file.write(h5ad_file.getvalue())
                    temp_file.flush()
                    try:
                        h5ad_preview = inspect_h5ad(Path(temp_file.name), None, matrix_source="X", scan_matrix=False)
                    except Exception as exc:
                        st.error(f"H5AD не прошёл предварительную проверку: {exc}")
            if h5ad_preview:
                st.success(
                    f"Структура прочитана: {h5ad_preview['cells']} клеток, "
                    f"{h5ad_preview['genes_or_features']} генов/признаков."
                )
                columns = h5ad_preview["cell_metadata_columns"]
                if columns:
                    preferred = next(
                        (name for name in columns if name.lower() in {
                            "cell_type", "celltype", "cell_type_label", "cell_ontology_class",
                            "predicted.celltype", "subclass_label"
                        }),
                        None,
                    )
                    options = ["— выбери колонку явно —", *columns]
                    selected = st.selectbox(
                        "Колонка, где указаны типы клеток",
                        options,
                        index=options.index(preferred) if preferred else 0,
                    )
                    cell_type_column = None if selected.startswith("—") else selected
                else:
                    st.error("В H5AD нет таблицы obs с описанием клеток. Прогноз блокируется.")
                matrix_options = ["X"]
                if h5ad_preview["raw_section_present"]:
                    matrix_options.append("raw.X")
                matrix_options.extend(f"layers:{name}" for name in h5ad_preview["matrix_layers"])
                matrix_source = st.selectbox(
                    "Какую матрицу анализировать",
                    matrix_options,
                    help="Выбирай источник, который подтвердила лаборатория. Это не определяет шкалу автоматически.",
                )
                with st.expander("Технические поля H5AD"):
                    st.write("Колонки клеток:", columns)
                    st.write("Колонки генов:", h5ad_preview["gene_metadata_columns"])
                    st.write("Слои матрицы:", h5ad_preview["matrix_layers"])
                    st.write("Есть raw-раздел:", h5ad_preview["raw_section_present"])
            if cell_type_column:
                st.caption(f"Для сохранения и подсчёта типов клеток будет использована колонка: {cell_type_column}.")
        else:
            st.caption("Выбери H5AD, чтобы посмотреть его obs и var перед сохранением.")
    else:
        c1, c2 = st.columns(2)
        with c1:
            matrix_file = st.file_uploader("matrix.mtx или matrix.mtx.gz", type=["mtx", "gz"], key="upload_mtx")
            features_file = st.file_uploader("features.tsv / genes.tsv (можно .gz)", type=["tsv", "gz"], key="upload_features")
        with c2:
            barcodes_file = st.file_uploader("barcodes.tsv (можно .gz)", type=["tsv", "gz"], key="upload_barcodes")
            annotations_file = st.file_uploader(
                "Таблица аннотаций клеток (CSV, TSV или XLSX)",
                type=["csv", "tsv", "xlsx"],
                key="upload_annotations",
            )
        barcode_column = cell_type_column = None
        if annotations_file is not None:
            try:
                from cellgemma_local_core import read_annotation_frame
                frame = read_annotation_frame(annotations_file.getvalue(), annotations_file.name)
                columns = [str(column) for column in frame.columns]
                if not columns:
                    raise ValueError("В таблице аннотаций не найдены колонки.")
                barcode_guess = next(
                    (x for x in columns if x.lower() in {"barcode", "barcodes", "cell_id", "cell"}),
                    None,
                )
                type_guess = next(
                    (x for x in columns if x.lower() in {"cell_type", "celltype", "cell_type_label", "cell_ontology_class"}),
                    None,
                )
                barcode_options = ["— выбери колонку —", *columns]
                a, b = st.columns(2)
                with a:
                    barcode_selection = st.selectbox(
                        "Колонка barcode",
                        barcode_options,
                        index=barcode_options.index(barcode_guess) if barcode_guess else 0,
                        key="annotation_barcode_column",
                    )
                    barcode_column = None if barcode_selection.startswith("—") else barcode_selection
                type_candidates = [column for column in columns if column != barcode_column]
                type_options = ["— выбери колонку —", *type_candidates]
                with b:
                    type_selection = st.selectbox(
                        "Колонка типа клеток",
                        type_options,
                        index=type_options.index(type_guess) if type_guess in type_candidates else 0,
                        key="annotation_cell_type_column",
                        disabled=not barcode_column or not type_candidates,
                    )
                    cell_type_column = None if type_selection.startswith("—") else type_selection
                if not type_candidates and barcode_column:
                    st.error("Для barcode и типа клетки нужны две разные колонки.")
                st.dataframe(frame.head(8), use_container_width=True, hide_index=True)
            except Exception as exc:
                st.error(f"Не удалось прочитать таблицу аннотаций: {exc}")
        if all(item is not None for item in (matrix_file, features_file, barcodes_file, annotations_file)):
            st.info("Для 10x требуются все три компонента матрицы и таблица с barcode и типом каждой клетки.")

    st.divider()
    st.subheader("Описание лабораторного исследования")
    organism = st.text_input("Организм", value="Homo sapiens")
    tissue = st.text_input("Ткань / источник клеток")
    matrix_scale = st.selectbox(
        "Что содержат значения в матрице?",
        options=[
            "unknown",
            "raw_umi_counts",
            "normalized_expression",
            "log_normalized_expression",
            "other",
        ],
        format_func=lambda value: {
            "unknown": "Неизвестно / лаборатория не уточнила",
            "raw_umi_counts": "Raw UMI / counts",
            "normalized_expression": "Нормализованная экспрессия",
            "log_normalized_expression": "Log-нормализованная экспрессия",
            "other": "Другое (поясню ниже)",
        }[value],
    )
    method_description = st.text_area(
        "Метод лаборатории (обязательно)",
        placeholder="Например: платформа, протокол получения scRNA-seq, подготовка библиотеки...",
        height=100,
    )
    processing_description = st.text_area(
        "Способ обработки данных (обязательно)",
        placeholder="QC, фильтрация, нормализация, batch correction, версия pipeline...",
        height=120,
    )
    control_available = st.checkbox("Лаборатория предоставила контрольный образец")
    control_description = st.text_area(
        "Описание контрольного образца",
        placeholder="Какой контроль, какие клетки, условия, репликаты и где находится файл...",
        disabled=not control_available,
    )
    if not control_available:
        st.caption("Будет явно сохранено: контрольный образец не предоставлен.")

    if st.button("Проверить файлы и сохранить образец", type="primary", use_container_width=True):
        uploaded_files = (
            [h5ad_file] if source_mode == "Один файл H5AD" and h5ad_file is not None
            else [matrix_file, features_file, barcodes_file, annotations_file]
            if source_mode == "Полный набор 10x" and all(
                value is not None for value in (matrix_file, features_file, barcodes_file, annotations_file)
            )
            else []
        )
        oversized = [upload.name for upload in uploaded_files if int(upload.size) > MAX_SINGLE_UPLOAD_BYTES]
        if oversized:
            st.error("Каждый файл должен быть не больше 128 МБ: " + ", ".join(oversized))
            return
        total_upload_bytes = sum(int(upload.size) for upload in uploaded_files)
        if total_upload_bytes > MAX_SAMPLE_UPLOAD_BYTES:
            st.error(
                "Суммарный размер файлов образца превышает безопасный лимит "
                "512 МБ для веб-загрузки. Не загружай большой файл через браузер: "
                "для крупных матриц нужен отдельный потоковый импорт с диска, "
                "чтобы не перегрузить память Mac."
            )
            return
        if not display_name.strip():
            st.error("Укажи название образца.")
            return
        if not method_description.strip() or not processing_description.strip():
            st.error("Заполни метод лаборатории и способ обработки данных.")
            return
        if control_available and not control_description.strip():
            st.error("Опиши контрольный образец или сними флажок, если его нет.")
            return

        progress = st.progress(0, text="Подготовка проверки")
        try:
            with st.status("Проверка входных данных", expanded=True) as status:
                if source_mode == "Один файл H5AD":
                    if h5ad_file is None or not cell_type_column:
                        raise ValueError("Для H5AD выбери файл и колонку с типом клеток.")
                    progress.progress(10, text="Сохранение временной копии H5AD")
                    with tempfile.NamedTemporaryFile(suffix=".h5ad") as temp_file:
                        temp_file.write(h5ad_file.getvalue())
                        temp_file.flush()
                        progress.progress(35, text="Проверка структуры, матрицы и аннотаций H5AD")
                        metadata = inspect_h5ad(
                            Path(temp_file.name), cell_type_column,
                            matrix_source=matrix_source, matrix_scale=matrix_scale,
                        )
                    metadata["selected_matrix_source"] = matrix_source
                    cell_types = metadata["cell_types"]
                    metadata["input_type"] = "h5ad"
                    assets = [("h5ad", safe_original_name(h5ad_file.name), h5ad_file.getvalue())]
                    progress.progress(70, text="Подготовка локального сохранения")
                else:
                    if any(item is None for item in (matrix_file, features_file, barcodes_file, annotations_file)):
                        raise ValueError("Для 10x загрузи matrix.mtx, features.tsv, barcodes.tsv и таблицу аннотаций.")
                    if not barcode_column or not cell_type_column or barcode_column == cell_type_column:
                        raise ValueError("Выбери две разные колонки: одну для barcode, другую для типа клетки.")
                    progress.progress(10, text="Проверка размеров и структуры файлов 10x")
                    matrix_info, annotation_info, cell_types, assets = parse_upload_for_10x(
                        matrix_file, features_file, barcodes_file, annotations_file,
                        barcode_column, cell_type_column, matrix_scale,
                    )
                    metadata = {
                        "input_type": "10x",
                        "matrix": matrix_info,
                        "annotations": annotation_info,
                    }
                    progress.progress(70, text="Проверка согласованности barcode")
                if matrix_scale == "unknown":
                    warnings.append("Тип матрицы/нормализация не подтверждены лабораторией.")
                if not control_available:
                    warnings.append("Контрольный образец не предоставлен.")
                metadata["laboratory_method_provided"] = True
                metadata["processing_description_provided"] = True
                progress.progress(85, text="Запись метаданных и контрольных сумм в локальную базу")
                dataset_id = save_uploads(
                    display_name, "h5ad" if source_mode == "Один файл H5AD" else "10x",
                    assets, method_description, processing_description,
                    control_available, control_description, organism, tissue,
                    matrix_scale, metadata, cell_types, warnings,
                )
                progress.progress(100, text="Готово")
                status.update(label="Файлы проверены и сохранены", state="complete", expanded=False)
            st.success(f"Образец сохранён. ID в базе: {dataset_id}.")
            st.write(f"Количество типов клеток: {len(cell_types)}")
            st.dataframe(pd.DataFrame(cell_types), use_container_width=True, hide_index=True)
            if warnings:
                st.warning("Есть предупреждения: " + " ".join(warnings))
            st.info(
                "Это проверка целостности и структуры входных файлов, а не прогноз CellGemma. "
                "Модель не запускалась, и биологическая совместимость декодера не подтверждена."
            )
        except Exception as exc:
            progress.empty()
            st.error(f"Сохранение остановлено. Никакой запуск модели не создавался: {type(exc).__name__}: {exc}")

    st.divider()
    st.subheader("Запуск CellGemma")
    st.button(
        "Запустить модельный тест",
        disabled=True,
        use_container_width=True,
        help="Запуск будет включён после отдельной реализации и независимой проверки production inference-конвейера.",
    )
    st.warning(
        "Запуск модели пока заблокирован намеренно. В репозитории есть демонстрационный ноутбук, "
        "но пока нет рабочего production-конвейера, который гарантированно выбирает матрицу, "
        "масштаб, Source, Mean Global и совместимый decoder для каждого образца. "
        "Подмена этого этапа фиктивным прогрессом или результатом может испортить сравнение."
    )


def delete_dataset(dataset_id: int) -> tuple[bool, str]:
    row = query_one(
        "SELECT * FROM cellgemma.datasets WHERE dataset_id = %s",
        (dataset_id,),
    )
    if not row:
        return False, "Образец не найден."
    references = query_one(
        "SELECT COUNT(*) AS n FROM cellgemma.analysis_batches WHERE dataset_id = %s",
        (dataset_id,),
    )["n"]
    if references:
        return False, "Нельзя удалить образец: на него ссылаются пакеты анализов. Сначала удалите зависимые записи."
    paths = query_all(
        "SELECT stored_path FROM cellgemma.dataset_assets WHERE dataset_id = %s",
        (dataset_id,),
    )
    with local_db_connection() as conn:
        with conn.transaction():
            audit_change(
                conn, "dataset", int(dataset_id), "delete",
                old_values={
                    "display_name": row.get("display_name"),
                    "source_type": row.get("source_type"),
                    "file_sha256": row.get("file_sha256"),
                },
            )
            conn.execute("DELETE FROM cellgemma.datasets WHERE dataset_id = %s", (dataset_id,))
    candidate = safe_storage_path(row["local_file_path"]) if row.get("local_file_path") else None
    if candidate and candidate.parent.exists():
        shutil.rmtree(candidate.parent, ignore_errors=True)
    else:
        for item in paths:
            stored = safe_storage_path(item["stored_path"])
            if stored and stored.exists():
                stored.unlink(missing_ok=True)
    return True, "Образец и его локальные файлы удалены."


def delete_run(run_id: int) -> tuple[bool, str]:
    row = query_one(
        "SELECT run_id, condition_id, attempt_number, attempt_kind, status "
        "FROM cellgemma.analysis_runs WHERE run_id = %s",
        (run_id,),
    )
    if not row:
        return False, "Попытка не найдена."
    child_runs = query_one(
        "SELECT COUNT(*) AS n FROM cellgemma.analysis_runs WHERE retry_of_run_id = %s",
        (run_id,),
    )["n"]
    if child_runs:
        return False, "Нельзя удалить попытку: на неё ссылаются последующие попытки. Удалите цепочку целиком после экспорта."
    artifact_rows = query_all(
        "SELECT local_file_path FROM cellgemma.analysis_artifacts WHERE run_id = %s",
        (run_id,),
    )
    artifact_paths = [
        safe_artifact_path(item["local_file_path"])
        for item in artifact_rows
        if item.get("local_file_path")
    ]
    with local_db_connection() as conn:
        with conn.transaction():
            audit_change(
                conn, "analysis_run", int(run_id), "delete",
                old_values={
                    "condition_id": row["condition_id"],
                    "attempt_number": row["attempt_number"],
                    "attempt_kind": row["attempt_kind"],
                    "status": row["status"],
                },
            )
            for table in (
                "analysis_run_validations",
                "analysis_events",
                "analysis_errors",
                "analysis_artifacts",
                "generation_chunks",
                "gene_results",
                "decoder_gene_values",
            ):
                conn.execute(f"DELETE FROM cellgemma.{table} WHERE run_id = %s", (run_id,))
            conn.execute("DELETE FROM cellgemma.analysis_runs WHERE run_id = %s", (run_id,))

    for candidate in artifact_paths:
        if candidate and candidate.is_file():
            candidate.unlink(missing_ok=True)
            parent = candidate.parent
            if parent != ARTIFACT_DIR.resolve() and ARTIFACT_DIR.resolve() in parent.parents:
                try:
                    parent.rmdir()
                except OSError:
                    pass
    return True, "Попытка, её записи и локальные файлы артефактов удалены."



def page_history() -> None:
    st.title("История и администрирование")
    if not display_schema_warning():
        return

    datasets = query_all(
        """
        SELECT dataset_id, display_name, source_type, validation_status, organism,
               tissue, created_at, normalization_method
        FROM cellgemma.datasets
        ORDER BY created_at DESC
        """
    )
    batches = query_all(
        """
        SELECT b.batch_id, b.batch_name, d.display_name AS dataset,
               b.status, b.created_at, b.notes
        FROM cellgemma.analysis_batches b
        JOIN cellgemma.datasets d USING (dataset_id)
        ORDER BY b.created_at DESC
        """
    )
    runs = query_all(
        """
        SELECT r.run_id, r.condition_id, r.attempt_number, r.attempt_kind,
               r.status, r.max_new_tokens, r.input_tokens, r.generated_tokens,
               r.finish_reason, r.attempt_reason, r.is_complete, r.response_validation_status,
               r.numeric_reconstruction_status, r.created_at, r.admin_note
        FROM cellgemma.analysis_runs r
        ORDER BY r.created_at DESC
        """
    )
    compounds = query_all(
        """
        SELECT compound_id, display_name, smiles, canonical_smiles, external_identifier, notes
        FROM cellgemma.compounds ORDER BY display_name
        """
    )

    t1, t2, t3, t4, t5 = st.tabs(["Образцы", "Пакеты", "Попытки и токены", "Препараты", "Подбор декодера"])
    with t1:
        st.subheader("Образцы")
        st.dataframe(pd.DataFrame(datasets), use_container_width=True, hide_index=True)
        if datasets:
            choices = {f"#{row['dataset_id']} · {row['display_name']}": row["dataset_id"] for row in datasets}
            selected_label = st.selectbox("Изменить образец", list(choices))
            selected_id = choices[selected_label]
            current = query_one("SELECT * FROM cellgemma.datasets WHERE dataset_id = %s", (selected_id,))
            with st.form("edit_dataset"):
                name = st.text_input("Название", value=current["display_name"])
                notes = st.text_area("Заметки", value=current["notes"] or "")
                method = st.text_area("Метод лаборатории", value=current.get("method_description") or "")
                processing = st.text_area("Обработка", value=current.get("processing_description") or "")
                control_text = st.text_area("Контрольный образец", value=current.get("control_sample_description") or "")
                save = st.form_submit_button("Сохранить изменения")
            if save:
                with local_db_connection() as conn:
                    with conn.transaction():
                        conn.execute(
                            """
                            UPDATE cellgemma.datasets
                            SET display_name = %s, notes = %s, method_description = %s,
                                processing_description = %s, control_sample_description = %s
                            WHERE dataset_id = %s
                            """,
                            (name.strip(), notes, method, processing, control_text, selected_id),
                        )
                        audit_change(
                            conn, "dataset", int(selected_id), "update",
                            old_values={
                                "display_name": current["display_name"],
                                "method_description": current.get("method_description"),
                                "processing_description": current.get("processing_description"),
                                "control_sample_description": current.get("control_sample_description"),
                            },
                            new_values={
                                "display_name": name.strip(),
                                "method_description": method,
                                "processing_description": processing,
                                "control_sample_description": control_text,
                            },
                        )
                st.success("Карточка образца обновлена.")
                st.rerun()
            st.markdown("**Удаление образца**")
            confirmation = st.text_input(
                f"Для удаления введи точное название: {current['display_name']}",
                key=f"delete_dataset_{selected_id}",
            )
            if st.button("Удалить образец и загруженные файлы", key=f"delete_dataset_btn_{selected_id}"):
                if confirmation != current["display_name"]:
                    st.error("Название не совпадает. Удаление отменено.")
                else:
                    ok, message = delete_dataset(selected_id)
                    st.success(message) if ok else st.error(message)
                    if ok:
                        st.rerun()
            st.divider()
            st.markdown("**Таблица типов клеток образца**")
            cell_type_rows = query_all(
                """
                SELECT dataset_cell_type_id, cell_type, cell_count,
                       annotation_source, description
                FROM cellgemma.dataset_cell_types
                WHERE dataset_id = %s
                ORDER BY cell_type
                """,
                (selected_id,),
            )
            st.dataframe(pd.DataFrame(cell_type_rows), use_container_width=True, hide_index=True)
            with st.form(f"add_cell_type_{selected_id}"):
                new_cell_type = st.text_input("Добавить тип клеток вручную")
                new_cell_count = st.number_input("Количество клеток", min_value=0, value=0, step=1)
                new_cell_description = st.text_input("Описание типа клеток")
                add_type = st.form_submit_button("Добавить тип клеток")
            if add_type:
                if not new_cell_type.strip():
                    st.error("Укажи название типа клеток.")
                else:
                    with local_db_connection() as conn:
                        with conn.transaction():
                            existing_type = conn.execute(
                                """
                                SELECT dataset_cell_type_id, cell_count, description
                                FROM cellgemma.dataset_cell_types
                                WHERE dataset_id = %s AND cell_type = %s
                                """,
                                (selected_id, new_cell_type.strip()),
                            ).fetchone()
                            saved_type_id = conn.execute(
                                """
                                INSERT INTO cellgemma.dataset_cell_types
                                    (dataset_id, cell_type, cell_count, annotation_source, description)
                                VALUES (%s, %s, %s, 'manual', %s)
                                ON CONFLICT (dataset_id, cell_type)
                                DO UPDATE SET cell_count = EXCLUDED.cell_count,
                                              description = EXCLUDED.description
                                RETURNING dataset_cell_type_id
                                """,
                                (selected_id, new_cell_type.strip(), int(new_cell_count), new_cell_description),
                            ).fetchone()["dataset_cell_type_id"]
                            audit_change(
                                conn, "dataset_cell_type",
                                int(saved_type_id),
                                "update" if existing_type else "create",
                                old_values=dict(existing_type) if existing_type else None,
                                new_values={
                                    "dataset_id": int(selected_id),
                                    "cell_type": new_cell_type.strip(),
                                    "cell_count": int(new_cell_count),
                                    "description": new_cell_description,
                                },
                            )
                    st.success("Тип клеток добавлен или обновлён.")
                    st.rerun()
            if cell_type_rows:
                type_map = {
                    f"{row['cell_type']} · {row['cell_count'] or 0} клеток": row
                    for row in cell_type_rows
                }
                selected_type_label = st.selectbox(
                    "Изменить описание типа клеток",
                    list(type_map),
                    key=f"edit_cell_type_select_{selected_id}",
                )
                selected_type = type_map[selected_type_label]
                with st.form(f"edit_cell_type_{selected_type['dataset_cell_type_id']}"):
                    type_description = st.text_area(
                        "Описание",
                        value=selected_type.get("description") or "",
                    )
                    update_type = st.form_submit_button("Сохранить описание")
                if update_type:
                    with local_db_connection() as conn:
                        with conn.transaction():
                            conn.execute(
                                """
                                UPDATE cellgemma.dataset_cell_types
                                SET description = %s
                                WHERE dataset_cell_type_id = %s
                                """,
                                (type_description, selected_type["dataset_cell_type_id"]),
                            )
                            audit_change(
                                conn, "dataset_cell_type", int(selected_type["dataset_cell_type_id"]), "update",
                                old_values={"cell_type": selected_type["cell_type"], "description": selected_type.get("description")},
                                new_values={"cell_type": selected_type["cell_type"], "description": type_description},
                            )
                    st.success("Описание типа клеток сохранено.")
                    st.rerun()
                used_in_conditions = query_one(
                    """
                    SELECT COUNT(*) AS n
                    FROM cellgemma.analysis_batches b
                    JOIN cellgemma.batch_conditions c USING (batch_id)
                    WHERE b.dataset_id = %s
                      AND c.exact_prompt_inputs->>'selected_cell_type' = %s
                    """,
                    (selected_id, selected_type["cell_type"]),
                )["n"]
                if used_in_conditions:
                    st.caption("Тип уже указан в условиях пакетов; удаление запрещено.")
                else:
                    delete_type_confirm = st.text_input(
                        f"Для удаления введи DELETE CELL TYPE {selected_type['cell_type']}",
                        key=f"delete_cell_type_confirm_{selected_type['dataset_cell_type_id']}",
                    )
                    if st.button(
                        "Удалить выбранный тип клеток",
                        key=f"delete_cell_type_{selected_type['dataset_cell_type_id']}",
                    ):
                        if delete_type_confirm != f"DELETE CELL TYPE {selected_type['cell_type']}":
                            st.error("Подтверждение не совпадает.")
                        else:
                            with local_db_connection() as conn:
                                with conn.transaction():
                                    conn.execute(
                                        "DELETE FROM cellgemma.dataset_cell_types WHERE dataset_cell_type_id = %s",
                                        (selected_type["dataset_cell_type_id"],),
                                    )
                                    audit_change(
                                        conn, "dataset_cell_type", int(selected_type["dataset_cell_type_id"]), "delete",
                                        old_values={"dataset_id": int(selected_id), "cell_type": selected_type["cell_type"]},
                                    )
                            st.success("Тип клеток удалён из метаданных. Исходная таблица аннотаций не изменялась.")
                            st.rerun()
        else:
            st.caption("Пока нет загруженных образцов. Создай первый на странице «Загрузка и проверка».")

    with t2:
        st.subheader("Пакеты сравнений")
        st.dataframe(pd.DataFrame(batches), use_container_width=True, hide_index=True)
        if datasets:
            with st.form("create_batch"):
                label_map = {f"#{row['dataset_id']} · {row['display_name']}": row["dataset_id"] for row in datasets}
                selected = st.selectbox("Образец для пакета", list(label_map))
                batch_name = st.text_input("Название пакета", placeholder="Например, сравнение 3 препаратов")
                notes = st.text_area("Комментарий")
                create = st.form_submit_button("Создать пакет")
            if create:
                with local_db_connection() as conn:
                    with conn.transaction():
                        new_batch_id = conn.execute(
                            """
                            INSERT INTO cellgemma.analysis_batches (dataset_id, batch_name, notes)
                            VALUES (%s, %s, %s)
                            RETURNING batch_id
                            """,
                            (label_map[selected], batch_name.strip() or None, notes),
                        ).fetchone()["batch_id"]
                        audit_change(
                            conn, "batch", int(new_batch_id), "create",
                            new_values={"dataset_id": int(label_map[selected]), "batch_name": batch_name.strip() or None, "notes": notes},
                        )
                st.success("Пакет создан как черновик. Добавь в него условия воздействия.")
                st.rerun()

        if batches:
            batch_ids = {f"#{row['batch_id']} · {row['batch_name'] or row['dataset']}": row['batch_id'] for row in batches}
            batch_label = st.selectbox("Выбрать пакет", list(batch_ids), key="batch_edit")
            bid = batch_ids[batch_label]
            batch_row = query_one("SELECT * FROM cellgemma.analysis_batches WHERE batch_id = %s", (bid,))
            with st.form("edit_batch"):
                batch_name_edit = st.text_input("Название пакета", value=batch_row["batch_name"] or "")
                batch_notes_edit = st.text_area("Комментарий пакета", value=batch_row["notes"] or "")
                save_batch = st.form_submit_button("Сохранить пакет")
            if save_batch:
                with local_db_connection() as conn:
                    with conn.transaction():
                        conn.execute(
                            "UPDATE cellgemma.analysis_batches SET batch_name = %s, notes = %s WHERE batch_id = %s",
                            (batch_name_edit, batch_notes_edit, bid),
                        )
                        audit_change(
                            conn, "batch", int(bid), "update",
                            old_values={"batch_name": batch_row["batch_name"], "notes": batch_row["notes"]},
                            new_values={"batch_name": batch_name_edit, "notes": batch_notes_edit},
                        )
                st.success("Пакет обновлён.")
                st.rerun()

            st.markdown("#### Условия внутри пакета")
            batch_conditions = query_all(
                """
                SELECT c.condition_id, c.sort_order, c.condition_type, c.compound_id,
                       c.compound_name_snapshot, c.smiles_snapshot, c.concentration_value,
                       c.concentration_unit, c.replicate_number,
                       c.exact_prompt_inputs,
                       COUNT(r.run_id) AS attempts
                FROM cellgemma.batch_conditions c
                LEFT JOIN cellgemma.analysis_runs r USING (condition_id)
                WHERE c.batch_id = %s
                GROUP BY c.condition_id
                ORDER BY c.sort_order
                """,
                (bid,),
            )
            st.dataframe(pd.DataFrame(batch_conditions), use_container_width=True, hide_index=True)

            compound_rows = query_all(
                "SELECT compound_id, display_name, smiles FROM cellgemma.compounds ORDER BY display_name"
            )
            compound_map = {
                f"#{row['compound_id']} · {row['display_name']}": row
                for row in compound_rows
            }
            type_map = {
                "Препарат": "drug",
                "Контроль носителя": "vehicle_control",
                "Необработанный контроль": "untreated_control",
                "Генетическое воздействие": "genetic_perturbation",
                "Другое": "other",
            }
            condition_label = st.selectbox(
                "Тип нового условия",
                list(type_map),
                key=f"new_condition_type_{bid}",
            )
            condition_type = type_map[condition_label]
            selected_compound = None
            if condition_type == "drug":
                if not compound_map:
                    st.warning("Сначала добавь препарат в справочник на вкладке «Препараты».")
                else:
                    compound_key = st.selectbox(
                        "Препарат из справочника",
                        list(compound_map),
                        key=f"new_compound_{bid}",
                    )
                    selected_compound = compound_map[compound_key]
            cell_type_rows = query_all(
                "SELECT cell_type FROM cellgemma.dataset_cell_types WHERE dataset_id = %s ORDER BY cell_type",
                (batch_row["dataset_id"],),
            )
            cell_type_options = ["Все типы клеток"] + [row["cell_type"] for row in cell_type_rows]
            with st.form(f"add_condition_{bid}"):
                concentration = st.number_input(
                    "Концентрация",
                    min_value=0.0,
                    value=0.5,
                    step=0.1,
                    format="%.8f",
                    disabled=condition_type != "drug",
                )
                concentration_unit = st.selectbox(
                    "Единица концентрации",
                    ["uM", "nM", "mM", "µg/mL", "mg/mL"],
                    disabled=condition_type != "drug",
                )
                selected_cell_type = st.selectbox("Тип клеток", cell_type_options)
                replicate_number = st.number_input("Номер повтора", min_value=1, value=1, step=1)
                condition_note = st.text_input("Примечание к условию")
                add_condition = st.form_submit_button(
                    "Добавить условие",
                    disabled=(condition_type == "drug" and (selected_compound is None or not selected_compound["smiles"])),
                )
            if add_condition:
                if condition_type == "drug" and concentration <= 0:
                    st.error("Для препарата концентрация должна быть больше нуля.")
                else:
                    next_order = query_one(
                        "SELECT COALESCE(MAX(sort_order), 0) + 1 AS n FROM cellgemma.batch_conditions WHERE batch_id = %s",
                        (bid,),
                    )["n"]
                    prompt_inputs = {
                        "selected_cell_type": None if selected_cell_type == "Все типы клеток" else selected_cell_type,
                        "admin_note": condition_note,
                    }
                    with local_db_connection() as conn:
                        new_condition_id = conn.execute(
                            """
                            INSERT INTO cellgemma.batch_conditions (
                                batch_id, sort_order, condition_type, compound_id,
                                compound_name_snapshot, smiles_snapshot,
                                concentration_value, concentration_unit,
                                replicate_number, exact_prompt_inputs
                            )
                            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                            RETURNING condition_id
                            """,
                            (
                                bid, next_order, condition_type,
                                selected_compound["compound_id"] if condition_type == "drug" else None,
                                selected_compound["display_name"] if condition_type == "drug" else None,
                                selected_compound["smiles"] if condition_type == "drug" else None,
                                concentration if condition_type == "drug" else None,
                                concentration_unit if condition_type == "drug" else None,
                                int(replicate_number), Jsonb(prompt_inputs),
                            ),
                        ).fetchone()["condition_id"]
                        audit_change(
                            conn, "batch_condition", int(new_condition_id), "create",
                            new_values={
                                "batch_id": int(bid),
                                "condition_type": condition_type,
                                "compound_name": selected_compound["display_name"] if condition_type == "drug" else None,
                                "concentration_value": concentration if condition_type == "drug" else None,
                                "concentration_unit": concentration_unit if condition_type == "drug" else None,
                                "replicate_number": int(replicate_number),
                                "exact_prompt_inputs": prompt_inputs,
                            },
                        )
                    st.success("Условие добавлено. Оно пока не запускалось на модели.")
                    st.rerun()

            if batch_conditions:
                condition_map = {
                    f"Условие #{row['condition_id']} · {row['compound_name_snapshot'] or row['condition_type']}": row
                    for row in batch_conditions
                }
                selected_condition_label = st.selectbox(
                    "Изменить или удалить условие",
                    list(condition_map),
                    key=f"edit_condition_select_{bid}",
                )
                selected_condition = condition_map[selected_condition_label]
                if int(selected_condition["attempts"]) == 0:
                    saved_prompt = selected_condition["exact_prompt_inputs"] or {}
                    with st.form(f"edit_condition_{selected_condition['condition_id']}"):
                        current_compound_label = next(
                            (
                                label for label, compound_row in compound_map.items()
                                if compound_row["compound_id"] == selected_condition["compound_id"]
                            ),
                            None,
                        )
                        edited_compound_key = None
                        edited_compound = None
                        if selected_condition["condition_type"] == "drug":
                            if not compound_map:
                                st.error("В справочнике нет препаратов. Сначала добавь препарат.")
                            else:
                                edited_compound_key = st.selectbox(
                                    "Препарат",
                                    list(compound_map),
                                    index=list(compound_map).index(current_compound_label)
                                    if current_compound_label in compound_map else 0,
                                    key=f"edit_condition_compound_{selected_condition['condition_id']}",
                                )
                                edited_compound = compound_map[edited_compound_key]
                        edited_concentration = st.number_input(
                            "Новая концентрация",
                            min_value=0.0,
                            value=float(selected_condition["concentration_value"] or 0.0),
                            step=0.1,
                            format="%.8f",
                            disabled=selected_condition["condition_type"] != "drug",
                        )
                        edited_unit = st.selectbox(
                            "Единица",
                            ["uM", "nM", "mM", "µg/mL", "mg/mL"],
                            index=(["uM", "nM", "mM", "µg/mL", "mg/mL"].index(selected_condition["concentration_unit"])
                                   if selected_condition["concentration_unit"] in ["uM", "nM", "mM", "µg/mL", "mg/mL"] else 0),
                            disabled=selected_condition["condition_type"] != "drug",
                        )
                        saved_cell_type = saved_prompt.get("selected_cell_type") or "Все типы клеток"
                        edited_cell_type = st.selectbox(
                            "Тип клеток для условия",
                            cell_type_options,
                            index=cell_type_options.index(saved_cell_type) if saved_cell_type in cell_type_options else 0,
                        )
                        edited_replicate = st.number_input(
                            "Номер повтора",
                            min_value=1,
                            value=int(selected_condition["replicate_number"]),
                            step=1,
                        )
                        save_condition = st.form_submit_button(
                            "Сохранить условие",
                            disabled=(
                                selected_condition["condition_type"] == "drug"
                                and (edited_compound is None or not edited_compound["smiles"])
                            ),
                        )
                    if save_condition:
                        if selected_condition["condition_type"] == "drug" and edited_concentration <= 0:
                            st.error("Концентрация должна быть больше нуля.")
                        else:
                            prompt_inputs = {
                                **saved_prompt,
                                "selected_cell_type": None if edited_cell_type == "Все типы клеток" else edited_cell_type,
                            }
                            with local_db_connection() as conn:
                                with conn.transaction():
                                    conn.execute(
                                        """
                                        UPDATE cellgemma.batch_conditions
                                        SET compound_id = %s, compound_name_snapshot = %s,
                                            smiles_snapshot = %s, concentration_value = %s,
                                            concentration_unit = %s, replicate_number = %s,
                                            exact_prompt_inputs = %s
                                        WHERE condition_id = %s
                                        """,
                                        (
                                            edited_compound["compound_id"] if edited_compound else None,
                                            edited_compound["display_name"] if edited_compound else None,
                                            edited_compound["smiles"] if edited_compound else None,
                                            edited_concentration if selected_condition["condition_type"] == "drug" else None,
                                            edited_unit if selected_condition["condition_type"] == "drug" else None,
                                            int(edited_replicate), Jsonb(prompt_inputs),
                                            selected_condition["condition_id"],
                                        ),
                                    )
                                    audit_change(
                                        conn, "batch_condition", int(selected_condition["condition_id"]), "update",
                                        old_values={
                                            "compound_id": selected_condition["compound_id"],
                                            "compound_name": selected_condition["compound_name_snapshot"],
                                            "smiles": selected_condition["smiles_snapshot"],
                                            "concentration_value": selected_condition["concentration_value"],
                                            "concentration_unit": selected_condition["concentration_unit"],
                                            "replicate_number": selected_condition["replicate_number"],
                                            "exact_prompt_inputs": saved_prompt,
                                        },
                                        new_values={
                                            "compound_id": edited_compound["compound_id"] if edited_compound else None,
                                            "compound_name": edited_compound["display_name"] if edited_compound else None,
                                            "smiles": edited_compound["smiles"] if edited_compound else None,
                                            "concentration_value": edited_concentration if selected_condition["condition_type"] == "drug" else None,
                                            "concentration_unit": edited_unit if selected_condition["condition_type"] == "drug" else None,
                                            "replicate_number": int(edited_replicate),
                                            "exact_prompt_inputs": prompt_inputs,
                                        },
                                    )
                            st.success("Условие обновлено.")
                            st.rerun()
                    confirm_condition = st.text_input(
                        f"Для удаления введи DELETE CONDITION {selected_condition['condition_id']}",
                        key=f"confirm_condition_{selected_condition['condition_id']}",
                    )
                    if st.button("Удалить выбранное условие", key=f"delete_condition_{selected_condition['condition_id']}"):
                        if confirm_condition != f"DELETE CONDITION {selected_condition['condition_id']}":
                            st.error("Подтверждение не совпадает.")
                        else:
                            with local_db_connection() as conn:
                                with conn.transaction():
                                    conn.execute(
                                        "DELETE FROM cellgemma.batch_conditions WHERE condition_id = %s",
                                        (selected_condition["condition_id"],),
                                    )
                                    audit_change(
                                        conn, "batch_condition", int(selected_condition["condition_id"]), "delete",
                                        old_values={
                                            "batch_id": int(bid),
                                            "condition_type": selected_condition["condition_type"],
                                            "compound_name": selected_condition["compound_name_snapshot"],
                                            "concentration_value": selected_condition["concentration_value"],
                                            "concentration_unit": selected_condition["concentration_unit"],
                                        },
                                    )
                            st.success("Условие удалено.")
                            st.rerun()
                else:
                    st.info("Условие уже связано с попытками запуска; редактирование и удаление заблокированы.")

            st.caption("Пакет удаляется только если в нём нет ни одной попытки запуска.")
            if st.button("Удалить выбранный пустой пакет", key="delete_batch"):
                existing = query_one(
                    """
                    SELECT COUNT(*) AS n FROM cellgemma.analysis_runs r
                    JOIN cellgemma.batch_conditions c USING (condition_id)
                    WHERE c.batch_id = %s
                    """,
                    (bid,),
                )["n"]
                if existing:
                    st.error("В пакете есть попытки запуска. Удаление заблокировано.")
                else:
                    with local_db_connection() as conn:
                        with conn.transaction():
                            audit_change(
                                conn, "batch", int(bid), "delete",
                                old_values={"batch_name": batch_row["batch_name"], "dataset_id": int(batch_row["dataset_id"])},
                            )
                            conn.execute("DELETE FROM cellgemma.batch_conditions WHERE batch_id = %s", (bid,))
                            conn.execute("DELETE FROM cellgemma.analysis_events WHERE batch_id = %s", (bid,))
                            conn.execute("DELETE FROM cellgemma.analysis_errors WHERE batch_id = %s", (bid,))
                            conn.execute("DELETE FROM cellgemma.analysis_artifacts WHERE batch_id = %s", (bid,))
                            conn.execute("DELETE FROM cellgemma.analysis_batches WHERE batch_id = %s", (bid,))
                    st.success("Пустой пакет удалён.")
                    st.rerun()

    with t3:
        st.subheader("Попытки запуска")
        st.dataframe(pd.DataFrame(runs), use_container_width=True, hide_index=True)
        if runs:
            total_input = sum(int(row["input_tokens"] or 0) for row in runs)
            total_output = sum(int(row["generated_tokens"] or 0) for row in runs)
            continuations = sum(1 for row in runs if row["attempt_kind"] == "continuation")
            c1, c2, c3 = st.columns(3)
            c1.metric("Input tokens", f"{total_input:,}".replace(",", " "))
            c2.metric("Output tokens", f"{total_output:,}".replace(",", " "))
            c3.metric("Продолжения после лимита", continuations)

            st.markdown("**Сводка расхода по каждому условию**")
            token_summary = query_all(
                """
                SELECT condition_id,
                       COUNT(*) AS attempts,
                       COUNT(*) FILTER (WHERE finish_reason = 'length') AS stopped_by_token_limit,
                       COUNT(*) FILTER (WHERE attempt_kind = 'continuation') AS continuations,
                       COALESCE(SUM(input_tokens), 0) AS input_tokens_total,
                       COALESCE(SUM(generated_tokens), 0) AS output_tokens_total,
                       COALESCE(SUM(input_tokens), 0) + COALESCE(SUM(generated_tokens), 0) AS all_tokens_total
                FROM cellgemma.analysis_runs
                GROUP BY condition_id
                ORDER BY condition_id
                """
            )
            st.dataframe(pd.DataFrame(token_summary), use_container_width=True, hide_index=True)
            st.caption(
                "Каждая строка ниже — отдельная попытка. finish_reason=length означает, "
                "что попытка достигла лимита и сама по себе не является полным результатом."
            )

            run_map = {f"Запуск #{row['run_id']} · попытка {row['attempt_number']} · {row['status']}": row["run_id"] for row in runs}
            run_label = st.selectbox("Просмотреть прогресс / изменить внутреннюю заметку", list(run_map))
            run_id = run_map[run_label]
            progress_run = next(row for row in runs if int(row["run_id"]) == int(run_id))
            if progress_run["status"] == "completed" and progress_run["is_complete"]:
                progress_percent = 100
            elif progress_run["max_new_tokens"] and progress_run["generated_tokens"] is not None:
                progress_percent = min(
                    99,
                    int(100 * int(progress_run["generated_tokens"]) / int(progress_run["max_new_tokens"])),
                )
            else:
                progress_percent = 0
            st.progress(
                progress_percent / 100,
                text=f"Состояние попытки: {progress_run['status']} · расчётный прогресс генерации {progress_percent}%",
            )
            if progress_run["finish_reason"] == "length":
                st.warning(
                    "Эта попытка остановилась на лимите выходных токенов. "
                    "Она должна остаться неполной; для продолжения создаётся новая связанная попытка."
                )
            run_note = query_one("SELECT admin_note FROM cellgemma.analysis_runs WHERE run_id = %s", (run_id,))
            with st.form("edit_run_note"):
                note = st.text_area("Внутренняя заметка", value=run_note["admin_note"] or "")
                save_note = st.form_submit_button("Сохранить заметку")
            if save_note:
                with local_db_connection() as conn:
                    with conn.transaction():
                        conn.execute(
                            "UPDATE cellgemma.analysis_runs SET admin_note = %s WHERE run_id = %s",
                            (note, run_id),
                        )
                        audit_change(
                            conn, "analysis_run", int(run_id), "update",
                            old_values={"admin_note": run_note["admin_note"]},
                            new_values={"admin_note": note},
                        )
                st.success("Заметка сохранена.")
                st.rerun()
            st.caption("Удаление попытки удаляет связанные вычисленные строки и историю её проверок.")
            confirm_run = st.text_input(f"Для удаления введи DELETE RUN {run_id}", key=f"confirm_run_{run_id}")
            if st.button("Удалить выбранную попытку", key=f"delete_run_btn_{run_id}"):
                if confirm_run != f"DELETE RUN {run_id}":
                    st.error("Подтверждение не совпадает.")
                else:
                    ok, message = delete_run(run_id)
                    st.success(message) if ok else st.error(message)
                    if ok:
                        st.rerun()
        else:
            st.caption("Модельные попытки появятся только после подключения проверенного inference-конвейера.")

    with t4:
        st.subheader("Справочник препаратов")
        st.dataframe(pd.DataFrame(compounds), use_container_width=True, hide_index=True)
        with st.form("add_compound"):
            compound_name = st.text_input("Название препарата")
            smiles = st.text_area("SMILES")
            external_id = st.text_input("Внешний идентификатор (если есть)")
            compound_notes = st.text_area("Комментарий")
            add_compound = st.form_submit_button("Добавить препарат")
        if add_compound:
            if not compound_name.strip():
                st.error("Укажи название препарата.")
            else:
                with local_db_connection() as conn:
                    with conn.transaction():
                        new_compound_id = conn.execute(
                            """
                            INSERT INTO cellgemma.compounds (display_name, smiles, external_identifier, notes)
                            VALUES (%s, %s, %s, %s)
                            RETURNING compound_id
                            """,
                            (compound_name.strip(), smiles.strip() or None, external_id.strip() or None, compound_notes),
                        ).fetchone()["compound_id"]
                        audit_change(
                            conn, "compound", int(new_compound_id), "create",
                            new_values={
                                "display_name": compound_name.strip(),
                                "smiles": smiles.strip() or None,
                                "external_identifier": external_id.strip() or None,
                            },
                        )
                st.success("Препарат добавлен.")
                st.rerun()
        if compounds:
            compound_map = {f"#{row['compound_id']} · {row['display_name']}": row["compound_id"] for row in compounds}
            selected_compound_label = st.selectbox("Изменить препарат", list(compound_map))
            selected_compound_id = compound_map[selected_compound_label]
            current_compound = query_one(
                "SELECT * FROM cellgemma.compounds WHERE compound_id = %s",
                (selected_compound_id,),
            )
            with st.form("edit_compound"):
                new_name = st.text_input("Название", value=current_compound["display_name"])
                new_smiles = st.text_area("SMILES", value=current_compound["smiles"] or "")
                new_external = st.text_input("Внешний ID", value=current_compound["external_identifier"] or "")
                new_notes = st.text_area("Заметки", value=current_compound["notes"] or "")
                update_compound = st.form_submit_button("Сохранить препарат")
            if update_compound:
                with local_db_connection() as conn:
                    with conn.transaction():
                        conn.execute(
                            """
                            UPDATE cellgemma.compounds
                            SET display_name = %s, smiles = %s, external_identifier = %s, notes = %s
                            WHERE compound_id = %s
                            """,
                            (new_name.strip(), new_smiles.strip() or None, new_external.strip() or None, new_notes, selected_compound_id),
                        )
                        audit_change(
                            conn, "compound", int(selected_compound_id), "update",
                            old_values={
                                "display_name": current_compound["display_name"],
                                "smiles": current_compound["smiles"],
                                "external_identifier": current_compound["external_identifier"],
                            },
                            new_values={
                                "display_name": new_name.strip(),
                                "smiles": new_smiles.strip() or None,
                                "external_identifier": new_external.strip() or None,
                            },
                        )
                st.success("Карточка препарата обновлена.")
                st.rerun()
            if st.button("Удалить препарат, если он ещё не используется", key="delete_compound"):
                try:
                    with local_db_connection() as conn:
                        with conn.transaction():
                            audit_change(
                                conn, "compound", int(selected_compound_id), "delete",
                                old_values={
                                    "display_name": current_compound["display_name"],
                                    "smiles": current_compound["smiles"],
                                    "external_identifier": current_compound["external_identifier"],
                                },
                            )
                            conn.execute("DELETE FROM cellgemma.compounds WHERE compound_id = %s", (selected_compound_id,))
                    st.success("Препарат удалён.")
                    st.rerun()
                except Exception:
                    st.error("Препарат связан с условиями анализа. Удаление запрещено.")


    with t5:
        st.subheader("Каталог и предварительный подбор ExpressionDecoder")
        st.info(
            "Подбор не выполняется по диагнозу. Укажи характеристики эксперимента "
            "так, как они указаны в лабораторном протоколе. Программа покажет только "
            "кандидатов; это ещё не разрешение на численную реконструкцию."
        )
        catalog = pd.DataFrame(list_decoder_profiles())
        st.dataframe(catalog, use_container_width=True, hide_index=True)

        st.markdown("#### Найти кандидатов по экспериментальному контексту")
        with st.form("decoder_candidate_assessment"):
            perturbation_map = {
                "Малые молекулы / препараты": "small_molecule",
                "CRISPRi — подавление генов": "crispri",
                "CRISPRa — усиление генов": "crispra",
                "CRISPR knockdown": "crispr_knockdown",
                "Цитокины": "cytokine",
                "Клиническое воздействие в исследовании": "clinical_treatment",
            }
            assay_map = {
                "Одноклеточный RNA-seq": "scrna_seq",
                "Bulk LINCS L1000": "bulk_l1000",
            }
            context_map = {
                "Раковая клеточная линия": "cancer_cell_line",
                "Другая клеточная линия": "cell_line",
                "PBMC / клетки периферической крови": "pbmc",
                "Первичная опухолевая ткань / микроокружение пациента": "patient_tumor",
                "Эмбриональные стволовые клетки человека": "human_embryonic_stem_cells",
            }
            left, right = st.columns(2)
            with left:
                perturbation_label = st.selectbox(
                    "Тип воздействия", list(perturbation_map),
                    key="decoder_perturbation_type",
                )
                assay_label = st.selectbox(
                    "Метод измерения", list(assay_map),
                    key="decoder_assay_modality",
                )
            with right:
                context_label = st.selectbox(
                    "Происхождение / клеточный контекст", list(context_map),
                    key="decoder_cell_context",
                )
                cell_line = st.text_input(
                    "Точная клеточная линия, если известна",
                    placeholder="Например: K562, A549, HepG2",
                    key="decoder_cell_line",
                )
            assess_clicked = st.form_submit_button("Найти подходящие варианты")

        if assess_clicked:
            candidates = find_decoder_candidates(
                perturbation_type=perturbation_map[perturbation_label],
                assay_modality=assay_map[assay_label],
                cell_context=context_map[context_label],
                cell_line=cell_line,
            )
            if candidates:
                st.warning(
                    "Найдены только предварительные кандидаты. Ни один не подтверждён "
                    "как совместимый и не может использоваться для реконструкции без "
                    "отдельной независимой проверки."
                )
                st.dataframe(pd.DataFrame(candidates), use_container_width=True, hide_index=True)
            else:
                st.error(
                    "Для указанного сочетания нет подходящего предварительно обученного декодера. "
                    "Программа не будет подставлять ближайший вариант. Для нового assay "
                    "нужны matched experimental data и отдельная оценка/обучение декодера."
                )



def fetch_verified_runs(batch_id: int | None = None) -> list[dict]:
    """Return only leaf attempts whose persisted rows reproduce the approved SHA-256."""
    filter_sql = ""
    params: tuple = ()
    if batch_id is not None:
        filter_sql = "AND b.batch_id = %s"
        params = (batch_id,)

    eligible: list[dict] = []
    with local_db_connection() as conn:
        with conn.transaction():
            conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
            candidates = conn.execute(
                f"""
                SELECT
                    r.run_id, r.condition_id, r.attempt_number, r.retry_of_run_id,
                    r.input_tokens, r.generated_tokens, r.max_new_tokens, r.finish_reason,
                    r.status, r.is_complete, r.response_validation_status,
                    r.numeric_reconstruction_status, r.decoder_compatibility_status,
                    r.source_fingerprint, r.source_scale, r.mean_global_dataset,
                    r.decoder_name, r.decoder_revision, r.model_name, r.model_revision,
                    r.prompt_template_id, r.prompt_text, r.prompt_sha256,
                    r.model_parameters, r.raw_model_response, r.metadata AS run_metadata,
                    r.result_fingerprint,
                    c.exact_prompt_inputs, c.condition_type, c.compound_name_snapshot,
                    c.smiles_snapshot, c.concentration_value, c.concentration_unit,
                    b.batch_id, b.batch_name, b.shared_parameters AS batch_shared_parameters,
                    b.mean_global_dataset AS batch_mean_global_dataset,
                    b.prompt_template_id AS batch_prompt_template_id,
                    b.model_name AS batch_model_name, b.model_revision AS batch_model_revision,
                    b.decoder_name AS batch_decoder_name, b.decoder_revision AS batch_decoder_revision,
                    b.decoder_compatibility_status AS batch_decoder_compatibility_status,
                    d.dataset_id, d.display_name AS dataset_name, d.file_sha256 AS dataset_file_sha256,
                    d.metadata AS dataset_metadata, d.source_type AS dataset_source_type, d.organism, d.tissue,
                    d.method_description, d.processing_description,
                    d.control_sample_available, d.control_sample_description,
                    d.normalization_method, d.assay, d.platform, d.pipeline_name,
                    d.pipeline_version, d.gene_identifier_namespace
                FROM cellgemma.analysis_runs r
                JOIN cellgemma.batch_conditions c USING (condition_id)
                JOIN cellgemma.analysis_batches b USING (batch_id)
                JOIN cellgemma.datasets d USING (dataset_id)
                WHERE r.status = 'completed'
                  AND r.is_complete = TRUE
                  AND r.finish_reason IS DISTINCT FROM 'length'
                  AND r.response_validation_status = 'valid'
                  AND r.numeric_reconstruction_status = 'available'
                  AND r.decoder_compatibility_status = 'compatible'
                  AND r.result_fingerprint IS NOT NULL
                  AND NOT EXISTS (
                      SELECT 1
                      FROM cellgemma.analysis_runs child
                      WHERE child.retry_of_run_id = r.run_id
                  )
                  AND NOT EXISTS (
                      SELECT 1
                      FROM cellgemma.analysis_runs later
                      WHERE later.condition_id = r.condition_id
                        AND later.attempt_number > r.attempt_number
                  )
                  {filter_sql}
                ORDER BY r.created_at
                """,
                params,
            ).fetchall()

            for candidate in candidates:
                run_id = int(candidate["run_id"])
                asset_rows = conn.execute(
                    """
                    SELECT asset_role, stored_path, sha256, size_bytes
                    FROM cellgemma.dataset_assets
                    WHERE dataset_id = %s
                    ORDER BY asset_id
                    """,
                    (candidate["dataset_id"],),
                ).fetchall()
                if not asset_rows:
                    continue

                asset_manifest: list[dict] = []
                actual_asset_hashes: list[str] = []
                files_valid = True
                for asset in asset_rows:
                    try:
                        local_path = safe_storage_path(asset["stored_path"])
                        if (
                            local_path is None
                            or not local_path.is_file()
                            or local_path.stat().st_size != int(asset["size_bytes"])
                        ):
                            files_valid = False
                            break
                        actual_sha256 = sha256_file(local_path)
                    except (OSError, RuntimeError, ValueError):
                        files_valid = False
                        break
                    if actual_sha256 != str(asset["sha256"]).strip():
                        files_valid = False
                        break
                    actual_asset_hashes.append(actual_sha256)
                    asset_manifest.append({
                        "asset_role": asset["asset_role"],
                        "sha256": actual_sha256,
                        "size_bytes": int(asset["size_bytes"]),
                    })
                if not files_valid:
                    continue
                actual_dataset_manifest = hashlib.sha256(
                    "".join(actual_asset_hashes).encode("utf-8")
                ).hexdigest()
                if actual_dataset_manifest != str(candidate["dataset_file_sha256"] or "").strip():
                    continue

                cell_type_manifest = conn.execute(
                    """
                    SELECT cell_type, cell_count, annotation_source, description, metadata
                    FROM cellgemma.dataset_cell_types
                    WHERE dataset_id = %s
                    ORDER BY cell_type
                    """,
                    (candidate["dataset_id"],),
                ).fetchall()
                qc_manifest = conn.execute(
                    """
                    SELECT check_name, status, details
                    FROM cellgemma.dataset_qc_checks
                    WHERE dataset_id = %s
                    ORDER BY check_name, details::text
                    """,
                    (candidate["dataset_id"],),
                ).fetchall()
                model_rows = conn.execute(
                    """
                    SELECT
                        g.species, g.gene_symbol, g.stable_gene_id,
                        gr.model_rank, gr.occurrence_number, gr.model_sign,
                        gr.raw_model_token, gr.source_value, gr.predicted_value,
                        gr.difference_value, gr.value_scale, gr.decoder_status,
                        gr.metadata
                    FROM cellgemma.gene_results gr
                    JOIN cellgemma.genes g USING (gene_id)
                    WHERE gr.run_id = %s
                    ORDER BY gr.model_rank, g.gene_symbol
                    """,
                    (run_id,),
                ).fetchall()
                decoder_rows = conn.execute(
                    """
                    SELECT
                        g.species, g.gene_symbol, g.stable_gene_id,
                        v.vector_position, v.source_value, v.mean_global_value,
                        v.residual_delta, v.predicted_expression,
                        v.predicted_change_vs_source, v.value_scale,
                        v.was_in_model_output, v.model_rank, v.model_sign
                    FROM cellgemma.decoder_gene_values v
                    JOIN cellgemma.genes g USING (gene_id)
                    WHERE v.run_id = %s
                    ORDER BY v.vector_position
                    """,
                    (run_id,),
                ).fetchall()
                validations = conn.execute(
                    """
                    SELECT validation_kind, validation_round, status,
                           validator_version, checks, discrepancies
                    FROM cellgemma.analysis_run_validations
                    WHERE run_id = %s
                    ORDER BY validation_kind, validation_round
                    """,
                    (run_id,),
                ).fetchall()

                run_metadata = {
                    key: candidate.get(key)
                    for key in (
                        "run_id", "condition_id", "attempt_number", "retry_of_run_id", "input_tokens",
                        "status", "is_complete", "finish_reason",
                        "response_validation_status", "numeric_reconstruction_status",
                        "decoder_compatibility_status", "model_name", "model_revision",
                        "prompt_template_id", "prompt_text", "prompt_sha256",
                        "model_parameters", "max_new_tokens", "generated_tokens",
                        "raw_model_response", "run_metadata", "source_fingerprint",
                        "source_scale", "mean_global_dataset", "decoder_name",
                        "decoder_revision", "exact_prompt_inputs", "condition_type",
                        "compound_name_snapshot", "smiles_snapshot", "concentration_value",
                        "concentration_unit", "batch_id", "batch_shared_parameters",
                        "batch_mean_global_dataset", "batch_prompt_template_id",
                        "batch_model_name", "batch_model_revision", "batch_decoder_name",
                        "batch_decoder_revision", "batch_decoder_compatibility_status",
                        "dataset_id", "dataset_file_sha256", "dataset_metadata",
                        "dataset_source_type", "organism", "tissue",
                        "method_description", "processing_description",
                        "normalization_method", "assay", "platform", "pipeline_name",
                        "pipeline_version", "gene_identifier_namespace",
                        "control_sample_available", "control_sample_description",
                    )
                }
                run_metadata["dataset_assets"] = asset_manifest
                run_metadata["dataset_cell_types"] = [dict(row) for row in cell_type_manifest]
                run_metadata["dataset_qc_checks"] = [dict(row) for row in qc_manifest]
                actual_fingerprint = canonical_result_fingerprint(
                    run_metadata,
                    [dict(row) for row in model_rows],
                    [dict(row) for row in decoder_rows],
                )
                stored_fingerprint = str(candidate["result_fingerprint"]).strip()
                validation_rows = [dict(row) for row in validations]

                if stored_fingerprint != actual_fingerprint:
                    continue
                if not validations_are_current(validation_rows, actual_fingerprint):
                    continue

                item = dict(candidate)
                item["result_fingerprint_verified_at_read"] = actual_fingerprint
                eligible.append(item)

    return eligible


def build_doctor_docx(
    batch_id: int,
    batch_name: str,
    runs: list[dict],
    results_by_run: dict[int, list[dict]],
    attempts_by_condition: dict[int, list[dict]],
) -> bytes:
    document = Document()
    document.add_heading("Отчёт по исследовательскому анализу CellGemma", 0)
    document.add_paragraph(f"Пакет: {batch_name}")
    document.add_paragraph("Отчёт сформирован из локальной базы данных CellGemma.")
    document.add_heading("Важные ограничения", level=1)
    document.add_paragraph(
        "Это результаты исследовательского модельного прогноза экспрессии генов, "
        "а не диагноз, клиническая рекомендация или доказательство эффективности лечения. "
        "Лабораторная концентрация in vitro не является дозой для пациента."
    )
    document.add_paragraph(
        "Знак + или − в исходном списке CellGemma обозначает остаточный сдвиг относительно "
        "Mean Global конкретного набора, а не прямое сравнение с исходным Source. "
        "Численная разница с Source приведена отдельно."
    )
    document.add_paragraph(
        "В отчёт допускаются только полностью завершённые запуски с совместимым decoder "
        "и четырьмя успешными записями повторной проверки от разных validator_version: два прохода проверки "
        "парсинга и два прохода проверки численной реконструкции."
    )

    for item in runs:
        run_id = int(item["run_id"])
        condition_id = int(item["condition_id"])
        document.add_heading(f"Условие · итоговый запуск #{run_id}", level=1)
        compound = item.get("compound_name_snapshot") or "Контроль / другое воздействие"
        concentration = item.get("concentration_value")
        unit = item.get("concentration_unit") or ""
        document.add_paragraph(f"Воздействие: {compound}")
        if item.get("smiles_snapshot"):
            document.add_paragraph(f"SMILES: {item['smiles_snapshot']}")
        if concentration is not None:
            document.add_paragraph(f"Концентрация: {concentration} {unit} (лабораторное условие)")
        document.add_paragraph(f"Образец: {item['dataset_name']}")
        prompt_metadata = item.get("exact_prompt_inputs") or {}
        document.add_paragraph(
            f"Выбранный тип клеток: {prompt_metadata.get('selected_cell_type') or 'все типы / не ограничен'}"
        )
        document.add_paragraph(f"Организм: {item.get('organism') or 'не указан'}")
        document.add_paragraph(f"Ткань / источник: {item.get('tissue') or 'не указан'}")
        document.add_paragraph(f"Описание метода лаборатории: {item.get('method_description') or 'не указано'}")
        document.add_paragraph(f"Обработка данных: {item.get('processing_description') or 'не указана'}")
        document.add_paragraph(f"Assay: {item.get('assay') or 'не указан'}")
        document.add_paragraph(f"Платформа: {item.get('platform') or 'не указана'}")
        document.add_paragraph(
            f"Файл образца SHA-256: {item.get('dataset_file_sha256') or 'не указан'}"
        )
        document.add_paragraph(
            f"Выбор типа клеток: {(item.get('exact_prompt_inputs') or {}).get('selected_cell_type') or 'все типы / не ограничен'}"
        )
        document.add_paragraph(
            f"Контрольная сумма результата повторно сверена при экспорте: "
            f"{item.get('result_fingerprint_verified_at_read') or 'не подтверждена'}"
        )
        document.add_paragraph(
            "Контрольный образец: "
            + (
                item.get("control_sample_description") or "предоставлен, описание не заполнено"
                if item.get("control_sample_available")
                else "не предоставлен"
            )
        )
        document.add_paragraph(f"Тип матрицы / нормализация по данным карточки: {item.get('normalization_method') or 'не указано'}")
        document.add_paragraph(f"Шкала Source: {item.get('source_scale') or 'не указана'}")
        document.add_paragraph(f"Mean Global: {item.get('mean_global_dataset') or 'не указан'}")
        document.add_paragraph(
            f"Модель: {item.get('model_name') or 'не указана'} "
            f"{item.get('model_revision') or ''}"
        )
        document.add_paragraph(
            f"Decoder: {item.get('decoder_name') or 'не указан'} "
            f"{item.get('decoder_revision') or ''}"
        )

        attempts = attempts_by_condition.get(condition_id, [])
        total_input = sum(int(attempt.get("input_tokens") or 0) for attempt in attempts)
        total_output = sum(int(attempt.get("generated_tokens") or 0) for attempt in attempts)
        document.add_paragraph(
            f"Суммарно по всем попыткам этого условия: input {total_input} токенов, "
            f"output {total_output} токенов, всего {total_input + total_output}."
        )
        attempt_table = document.add_table(rows=1, cols=8)
        attempt_table.style = "Light List Accent 1"
        for cell, heading in zip(
            attempt_table.rows[0].cells,
            ["Попытка", "Тип", "Лимит output", "Input / output", "finish_reason", "Статус", "Продолжает", "Причина"],
        ):
            cell.text = heading
        for attempt in attempts:
            cells = attempt_table.add_row().cells
            values = [
                str(attempt["attempt_number"]),
                str(attempt["attempt_kind"]),
                "" if attempt["max_new_tokens"] is None else str(attempt["max_new_tokens"]),
                f"{attempt.get('input_tokens') or 0} / {attempt.get('generated_tokens') or 0}",
                str(attempt.get("finish_reason") or ""),
                str(attempt.get("status") or ""),
                "" if attempt.get("retry_of_run_id") is None else str(attempt["retry_of_run_id"]),
                str(attempt.get("attempt_reason") or ""),
            ]
            for cell, value in zip(cells, values):
                cell.text = value

        rows = results_by_run.get(run_id, [])
        table = document.add_table(rows=1, cols=8)
        table.style = "Light List Accent 1"
        headers = ["Ген", "Знак", "Ранг", "Source", "Расчётное", "Разница с Source", "Шкала", "В списке"]
        for cell, heading in zip(table.rows[0].cells, headers):
            cell.text = heading
        for row in rows:
            cells = table.add_row().cells
            values = [
                row["gene_symbol"],
                row.get("model_sign") or "",
                "" if row.get("model_rank") is None else str(row["model_rank"]),
                "" if row.get("source_value") is None else str(row["source_value"]),
                "" if row.get("predicted_expression") is None else str(row["predicted_expression"]),
                "" if row.get("predicted_change_vs_source") is None else str(row["predicted_change_vs_source"]),
                row.get("value_scale") or "",
                "Да" if row["was_in_model_output"] else "Нет",
            ]
            for cell, value in zip(cells, values):
                cell.text = value
        document.add_paragraph(
            "Пустые численные значения означают, что ген не был включён в список модели "
            "или соответствующая реконструкция отсутствует. Они не заменяются нулями."
        )

    document.add_paragraph(
        "Биологическое значение изменений должно оцениваться исследовательской командой "
        "в контексте типа клеток, assay, нормализации и экспериментального дизайна. "
        "Этот документ не выбирает препарат, не определяет клиническую дозу и не назначает лечение."
    )
    output = BytesIO()
    document.save(output)
    return output.getvalue()


def page_compare_export() -> None:
    st.title("Сравнение и экспорт отчётов")
    if not display_schema_warning():
        return
    eligible = fetch_verified_runs()
    st.caption(
        "Результаты попадают сюда только после четырёх успешных проверок, подтверждения "
        "полноты генерации и совместимости декодера."
    )
    if not eligible:
        st.info(
            "Пока нет запусков, допущенных к сравнению. Неполные, непроверенные и "
            "несовместимые результаты не показываются как итоговые."
        )
        return

    batch_map: dict[str, int] = {}
    for row in eligible:
        label = f"Пакет #{row['batch_id']} · {row['batch_name'] or row['dataset_name']}"
        batch_map[label] = int(row["batch_id"])
    selected_batch_label = st.selectbox("Выбери пакет", list(batch_map))
    batch_id = batch_map[selected_batch_label]
    selected_runs = fetch_verified_runs(batch_id)
    if len(selected_runs) < 2:
        st.warning("Для сравнения нужно не менее двух завершённых и проверенных условий.")
        return

    signatures = {
        (
            row["dataset_id"],
            row.get("dataset_file_sha256"),
            (row.get("exact_prompt_inputs") or {}).get("selected_cell_type"),
            row["source_fingerprint"],
            row["source_scale"],
            row["mean_global_dataset"],
            row["decoder_name"],
            row["decoder_revision"],
            row["model_name"],
            row["model_revision"],
            row["prompt_template_id"],
            json.dumps(row.get("model_parameters") or {}, sort_keys=True, ensure_ascii=False),
        )
        for row in selected_runs
    }
    if len(signatures) != 1 or any(value is None for value in next(iter(signatures), ())):
        st.error(
            "Сравнение заблокировано: Source, шкала, Mean Global или версия decoder "
            "не совпадают либо не указаны. Не буду вычислять общий максимум/минимум "
            "на несопоставимых данных."
        )
        return

    run_ids = [int(row["run_id"]) for row in selected_runs]
    placeholders = ", ".join(["%s"] * len(run_ids))
    values = query_all(
        f"""
        SELECT v.run_id, g.gene_symbol, v.model_sign, v.model_rank,
               v.source_value, v.predicted_expression, v.predicted_change_vs_source,
               v.value_scale, v.was_in_model_output
        FROM cellgemma.decoder_gene_values v
        JOIN cellgemma.genes g USING (gene_id)
        WHERE v.run_id IN ({placeholders})
        ORDER BY g.gene_symbol, v.run_id
        """,
        tuple(run_ids),
    )
    if not values:
        st.warning("В проверенных запусках пока нет сохранённого численного вектора декодера.")
        return

    run_labels = {
        int(row["run_id"]): (
            f"{row.get('compound_name_snapshot') or 'Условие'} "
            f"{row.get('concentration_value') or ''} {row.get('concentration_unit') or ''} "
            f"(запуск #{row['run_id']})"
        ).strip()
        for row in selected_runs
    }
    frame = pd.DataFrame(values)
    frame["condition"] = frame["run_id"].map(run_labels)
    included = frame[frame["was_in_model_output"] == True].copy()
    if included.empty:
        st.warning("В сохранённых векторах нет генов, включённых в список CellGemma.")
        return
    if included["predicted_change_vs_source"].isna().any() or included["source_value"].isna().any():
        st.error("Сравнение заблокировано: у одного или нескольких включённых генов отсутствует Source или численная разница.")
        return
    scales = set(included["value_scale"].dropna().astype(str))
    if len(scales) != 1 or included["value_scale"].isna().any():
        st.error("Сравнение заблокировано: численные значения имеют разные или неизвестные шкалы.")
        return
    source_counts = included.groupby("gene_symbol")["source_value"].nunique(dropna=False)
    if (source_counts > 1).any():
        st.error("Сравнение заблокировано: исходное Source-значение одного или нескольких генов различается между условиями.")
        return
    pivot = included.pivot_table(
        index="gene_symbol",
        columns="condition",
        values="predicted_change_vs_source",
        aggfunc="first",
        dropna=False,
    )
    condition_columns = list(pivot.columns)
    pivot["Наибольшая разница"] = pivot[condition_columns].max(axis=1, skipna=True)
    pivot["Наименьшая разница"] = pivot[condition_columns].min(axis=1, skipna=True)
    st.subheader("Сравнение численной разницы с исходным Source")
    st.dataframe(pivot.sort_index(), use_container_width=True)
    st.caption(
        "Пустая ячейка означает, что ген не включён в соответствующий список или "
        "для него нет численного результата. Это не нулевое изменение. "
        "Максимум и минимум считаются только между сопоставимыми завершёнными запусками."
    )

    all_rows = frame.copy()
    csv_bytes = all_rows.to_csv(index=False).encode("utf-8-sig")
    batch_name = selected_batch_label
    results_by_run = {
        run_id: query_all(
            """
            SELECT g.gene_symbol, v.model_sign, v.model_rank, v.source_value,
                   v.predicted_expression, v.predicted_change_vs_source,
                   v.was_in_model_output, v.value_scale
            FROM cellgemma.decoder_gene_values v
            JOIN cellgemma.genes g USING (gene_id)
            WHERE v.run_id = %s AND v.was_in_model_output = TRUE
            ORDER BY v.vector_position
            """,
            (run_id,),
        )
        for run_id in run_ids
    }
    condition_ids = sorted({int(row["condition_id"]) for row in selected_runs})
    attempts_by_condition = {
        condition_id: query_all(
            """
            SELECT attempt_number, attempt_kind, status, max_new_tokens,
                   input_tokens, generated_tokens, finish_reason, retry_of_run_id, attempt_reason
            FROM cellgemma.analysis_runs
            WHERE condition_id = %s
            ORDER BY attempt_number
            """,
            (condition_id,),
        )
        for condition_id in condition_ids
    }
    docx_bytes = build_doctor_docx(
        batch_id,
        batch_name,
        selected_runs,
        results_by_run,
        attempts_by_condition,
    )
    left, right = st.columns(2)
    with left:
        st.download_button(
            "Скачать отчёт для врача (DOCX)",
            data=docx_bytes,
            file_name=f"cellgemma_batch_{batch_id}_doctor_report.docx",
            mime="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            use_container_width=True,
        )
    with right:
        st.download_button(
            "Скачать полный вектор и результаты (CSV)",
            data=csv_bytes,
            file_name=f"cellgemma_batch_{batch_id}_gene_values.csv",
            mime="text/csv",
            use_container_width=True,
        )


def main() -> None:
    st.set_page_config(
        page_title="CellGemma — локальная админка",
        page_icon="🧬",
        layout="wide",
        initial_sidebar_state="expanded",
    )
    require_local_only()
    st.sidebar.caption("LOCAL ONLY · пароль в интерфейсе не требуется")
    pages = st.navigation(
        [
            st.Page(page_overview, title="Обзор", icon="🏠", default=True),
            st.Page(page_history, title="История и админка", icon="🗂️"),
            st.Page(page_upload, title="Загрузка и проверка", icon="🧪"),
            st.Page(page_compare_export, title="Сравнение и экспорт", icon="📄"),
        ]
    )
    pages.run()


if __name__ == "__main__":
    main()
