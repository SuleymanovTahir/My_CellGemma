from __future__ import annotations

import gzip
import hashlib
import json
import math
import re
import sqlite3
import tempfile
from pathlib import Path
from typing import Any, BinaryIO, TextIO


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(8 * 1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def safe_original_name(name: str) -> str:
    """Keep a readable basename while excluding paths and unsafe characters."""
    basename = Path(name.replace("\\", "/")).name
    basename = re.sub(r"[^0-9A-Za-zА-Яа-яЁё._() -]+", "_", basename).strip(" .")
    if not basename:
        raise ValueError("У файла отсутствует безопасное имя.")
    return basename[:180]


def open_text(path: Path) -> TextIO:
    if path.name.lower().endswith(".gz"):
        return gzip.open(path, "rt", encoding="utf-8-sig", newline="")
    return path.open("rt", encoding="utf-8-sig", newline="")


def _read_identifier_file(path: Path, *, features: bool) -> list[str]:
    values: list[str] = []
    with open_text(path) as handle:
        for line_number, line in enumerate(handle, start=1):
            if not line.strip():
                continue
            fields = line.rstrip("\r\n").split("\t")
            if features and len(fields) < 2:
                raise ValueError(
                    f"{path.name}: в строке {line_number} ожидаются как минимум ID и название признака."
                )
            value = fields[0].strip()
            if not value:
                raise ValueError(f"{path.name}: пустой идентификатор в строке {line_number}.")
            values.append(value)
    if not values:
        raise ValueError(f"Файл {path.name} пуст.")
    if len(values) != len(set(values)):
        raise ValueError(f"В файле {path.name} обнаружены повторяющиеся идентификаторы.")
    return values


def _read_10x_feature_types(path: Path) -> list[str]:
    feature_types: set[str] = set()
    with open_text(path) as handle:
        for line in handle:
            if not line.strip():
                continue
            fields = line.rstrip("\r\n").split("\t")
            if len(fields) >= 3 and fields[2].strip():
                feature_types.add(fields[2].strip())
    return sorted(feature_types)


def validate_10x_files(
    matrix_path: Path,
    features_path: Path,
    barcodes_path: Path,
    *,
    matrix_scale: str = "unknown",
) -> dict[str, Any]:
    """Stream-check 10x files; use a disk-backed index to reject duplicate coordinates."""
    features = _read_identifier_file(features_path, features=True)
    barcodes = _read_identifier_file(barcodes_path, features=False)
    feature_types = _read_10x_feature_types(features_path)
    if feature_types and {value.casefold() for value in feature_types} != {"gene expression"}:
        raise ValueError(
            "features.tsv содержит не только Gene Expression. "
            "Не смешивай антительные/CRISPR-признаки с генами; попроси лабораторию "
            "предоставить согласованный gene-expression matrix."
        )

    with open_text(matrix_path) as handle:
        first = handle.readline().strip()
        parts = first.split()
        if len(parts) < 5 or parts[0] != "%%MatrixMarket":
            raise ValueError("matrix.mtx: отсутствует корректный заголовок MatrixMarket.")
        if parts[1].lower() != "matrix" or parts[2].lower() != "coordinate":
            raise ValueError("Поддерживается только координатный MatrixMarket формат 10x.")
        numeric_type = parts[3].lower()
        if numeric_type not in {"integer", "real", "pattern"}:
            raise ValueError(f"Неподдерживаемый тип значений MatrixMarket: {numeric_type}.")
        if parts[4].lower() != "general":
            raise ValueError("Для 10x ожидается MatrixMarket с типом симметрии general.")

        dimensions = None
        for line in handle:
            stripped = line.strip()
            if stripped and not stripped.startswith("%"):
                dimensions = stripped.split()
                break
        if not dimensions or len(dimensions) != 3:
            raise ValueError("В matrix.mtx не найдена строка размеров матрицы.")
        try:
            n_features, n_barcodes, declared_nnz = map(int, dimensions)
        except ValueError as exc:
            raise ValueError("Некорректная строка размеров matrix.mtx.") from exc
        if min(n_features, n_barcodes) <= 0 or declared_nnz < 0:
            raise ValueError("Размеры матрицы должны быть положительными, число записей — неотрицательным.")
        if n_features != len(features):
            raise ValueError(
                f"Размер матрицы по строкам ({n_features}) не совпадает с числом features ({len(features)})."
            )
        if n_barcodes != len(barcodes):
            raise ValueError(
                f"Размер матрицы по столбцам ({n_barcodes}) не совпадает с числом barcodes ({len(barcodes)})."
            )
        if declared_nnz > 50_000_000:
            raise ValueError(
                "В matrix.mtx более 50 млн ненулевых записей. "
                "Для такого набора нужен отдельный потоковый импорт с расширенным лимитом."
            )

        observed_nnz = 0
        with tempfile.TemporaryDirectory(prefix="cellgemma_matrix_check_") as duplicate_dir:
            duplicate_db = sqlite3.connect(str(Path(duplicate_dir) / "coordinates.sqlite"))
            try:
                duplicate_db.execute("PRAGMA journal_mode=OFF")
                duplicate_db.execute("PRAGMA synchronous=OFF")
                duplicate_db.execute(
                    "CREATE TABLE seen_coordinates ("
                    "row_index INTEGER NOT NULL, column_index INTEGER NOT NULL, "
                    "PRIMARY KEY (row_index, column_index)) WITHOUT ROWID"
                )
                for line_number, line in enumerate(handle, start=1):
                    stripped = line.strip()
                    if not stripped or stripped.startswith("%"):
                        continue
                    fields = stripped.split()
                    expected_fields = 2 if numeric_type == "pattern" else 3
                    if len(fields) != expected_fields:
                        raise ValueError(f"Некорректная запись matrix.mtx около строки {line_number}.")
                    try:
                        row_index, column_index = int(fields[0]), int(fields[1])
                    except ValueError as exc:
                        raise ValueError(
                            f"Некорректный индекс matrix.mtx около строки {line_number}."
                        ) from exc

                    if numeric_type == "pattern":
                        value = 1
                    elif numeric_type == "integer":
                        try:
                            value = int(fields[2])
                        except ValueError as exc:
                            raise ValueError(
                                f"В integer-матрице matrix.mtx найдено нецелое значение около строки {line_number}."
                            ) from exc
                    else:
                        try:
                            value = float(fields[2])
                        except ValueError as exc:
                            raise ValueError(
                                f"Некорректное числовое значение matrix.mtx около строки {line_number}."
                            ) from exc

                    if not (1 <= row_index <= n_features and 1 <= column_index <= n_barcodes):
                        raise ValueError(f"Индекс за пределами матрицы около строки {line_number}.")
                    if numeric_type == "real":
                        if not math.isfinite(value) or value < 0:
                            raise ValueError(
                                f"Найдено отрицательное или нечисловое значение около строки {line_number}."
                            )
                        if matrix_scale == "raw_umi_counts" and not math.isclose(
                            value, round(value), rel_tol=0.0, abs_tol=1e-8
                        ):
                            raise ValueError(
                                "Для шкалы raw UMI/counts MatrixMarket содержит дробные значения. "
                                "Проверь у лаборатории, действительно ли это исходные counts."
                            )
                    elif value < 0:
                        raise ValueError(f"Найдено отрицательное значение около строки {line_number}.")

                    try:
                        duplicate_db.execute(
                            "INSERT INTO seen_coordinates (row_index, column_index) VALUES (?, ?)",
                            (row_index, column_index),
                        )
                    except sqlite3.IntegrityError as exc:
                        raise ValueError(
                            f"В matrix.mtx повторяется координата gene={row_index}, cell={column_index} "
                            f"(около строки {line_number})."
                        ) from exc
                    observed_nnz += 1
            finally:
                duplicate_db.close()

        if observed_nnz != declared_nnz:
            raise ValueError(
                f"В matrix.mtx указано {declared_nnz} записей, но прочитано {observed_nnz}."
            )

    return {
        "genes_or_features": n_features,
        "cells": n_barcodes,
        "nonzero_entries": declared_nnz,
        "matrix_format": "MatrixMarket coordinate general",
        "matrix_numeric_type": numeric_type,
        "matrix_scale_checked": matrix_scale,
        "features_unique": True,
        "barcodes_unique": True,
        "feature_types": feature_types,
        "matrix_stream_check": "passed",
        "duplicate_coordinate_check": "passed",
    }


def read_annotation_frame(data: bytes, filename: str):
    """Read a user-supplied cell annotation sheet. Pandas is imported only when needed."""
    import io
    import pandas as pd

    suffix = Path(filename).suffix.lower()
    if suffix == ".xlsx":
        return pd.read_excel(io.BytesIO(data), dtype="string")
    if suffix in {".csv", ".tsv"}:
        separator = "\t" if suffix == ".tsv" else ","
        return pd.read_csv(io.BytesIO(data), sep=separator, dtype="string")
    raise ValueError("Таблица аннотаций должна быть в формате CSV, TSV или XLSX.")


def validate_cell_annotations(
    data: bytes,
    filename: str,
    barcode_column: str,
    cell_type_column: str,
    expected_barcodes: list[str],
) -> dict[str, Any]:
    if not barcode_column or not cell_type_column or barcode_column == cell_type_column:
        raise ValueError("Колонки barcode и типа клетки должны быть выбраны и должны отличаться.")
    frame = read_annotation_frame(data, filename)
    if frame.empty or len(frame.columns) == 0:
        raise ValueError("Таблица аннотаций пустая или не содержит колонок.")
    for column in (barcode_column, cell_type_column):
        if column not in frame.columns:
            raise ValueError(f"В таблице аннотаций не найдена колонка «{column}».")
    barcodes = frame[barcode_column].astype("string").str.strip()
    cell_types = frame[cell_type_column].astype("string").str.strip()
    if barcodes.isna().any() or (barcodes == "").any():
        raise ValueError("В таблице аннотаций есть пустые barcode.")
    if cell_types.isna().any() or (cell_types == "").any():
        raise ValueError("В таблице аннотаций есть клетки без типа клеток.")
    if barcodes.duplicated().any():
        raise ValueError("В таблице аннотаций barcode должны быть уникальными.")

    expected = set(expected_barcodes)
    supplied = set(barcodes.tolist())
    missing = expected - supplied
    extra = supplied - expected
    if missing or extra:
        raise ValueError(
            f"Аннотации не совпадают с barcode набора: без аннотации {len(missing)}, "
            f"лишних barcode {len(extra)}. Исправь таблицу, не продолжай с неполным соответствием."
        )

    counts = cell_types.value_counts(dropna=False).to_dict()
    return {
        "cells_annotated": int(len(frame)),
        "cell_types": [
            {"cell_type": str(name), "cell_count": int(count)}
            for name, count in counts.items()
        ],
        "barcode_column": barcode_column,
        "cell_type_column": cell_type_column,
        "annotation_status": "passed",
    }


def inspect_h5ad(
    path: Path,
    cell_type_column: str | None = None,
    *,
    matrix_source: str = "X",
    scan_matrix: bool = True,
    matrix_scale: str = "unknown",
) -> dict[str, Any]:
    """Inspect an explicitly selected H5AD matrix without inferring its biological meaning."""
    import anndata as ad
    import numpy as np
    from scipy import sparse

    obj = None
    try:
        obj = ad.read_h5ad(path, backed="r")
        if obj.n_obs <= 0 or obj.n_vars <= 0:
            raise ValueError("H5AD не содержит клеток или генов.")
        if not obj.obs_names.is_unique:
            raise ValueError("В H5AD повторяются идентификаторы клеток (obs_names).")

        layer_names = [str(name) for name in obj.layers.keys()]
        if matrix_source == "X":
            matrix = obj.X
            selected_var_names = obj.var_names
            selected_gene_columns = [str(column) for column in obj.var.columns]
        elif matrix_source == "raw.X":
            if obj.raw is None:
                raise ValueError("В H5AD отсутствует raw.X, поэтому выбрать эту матрицу нельзя.")
            matrix = obj.raw.X
            selected_var_names = obj.raw.var_names
            selected_gene_columns = [str(column) for column in obj.raw.var.columns]
        elif matrix_source.startswith("layers:"):
            layer_name = matrix_source.split(":", 1)[1]
            if not layer_name or layer_name not in obj.layers:
                raise ValueError(f"В H5AD отсутствует слой «{layer_name}».")
            matrix = obj.layers[layer_name]
            selected_var_names = obj.var_names
            selected_gene_columns = [str(column) for column in obj.var.columns]
        else:
            raise ValueError(
                "Неизвестный источник матрицы H5AD. Выбери X, raw.X или конкретный слой."
            )

        if not selected_var_names.is_unique:
            raise ValueError(
                f"В выбранной матрице {matrix_source} повторяются идентификаторы генов/признаков."
            )
        if len(matrix.shape) != 2 or int(matrix.shape[0]) != int(obj.n_obs):
            raise ValueError(f"Размерность выбранной матрицы {matrix_source} не совпадает с obs.")
        if int(matrix.shape[1]) != len(selected_var_names):
            raise ValueError(f"Размерность выбранной матрицы {matrix_source} не совпадает с var.")

        obs_columns = [str(column) for column in obj.obs.columns]
        result: dict[str, Any] = {
            "cells": int(obj.n_obs),
            "genes_or_features": int(matrix.shape[1]),
            "cell_metadata_columns": obs_columns,
            "gene_metadata_columns": selected_gene_columns,
            "matrix_layers": layer_names,
            "raw_section_present": obj.raw is not None,
            "matrix_source": matrix_source,
            "matrix_shape": [int(matrix.shape[0]), int(matrix.shape[1])],
            "matrix_validation": "passed",
            "matrix_scale_checked": matrix_scale,
        }

        if scan_matrix:
            for row_start in range(0, int(obj.n_obs), 512):
                block = matrix[row_start : min(row_start + 512, int(obj.n_obs))]
                values = block.data if sparse.issparse(block) else np.asarray(block)
                if values.size and not np.isfinite(values).all():
                    raise ValueError(
                        f"В выбранной матрице H5AD ({matrix_source}) обнаружены NaN или бесконечные значения."
                    )
                if values.size and (values < 0).any():
                    raise ValueError(
                        f"В выбранной матрице H5AD ({matrix_source}) обнаружены отрицательные значения."
                    )
                if matrix_scale == "raw_umi_counts" and values.size:
                    rounded = np.rint(values)
                    if not np.allclose(values, rounded, rtol=0.0, atol=1e-8):
                        raise ValueError(
                            f"Для шкалы raw UMI/counts матрица {matrix_source} содержит дробные значения. "
                            "Проверь у лаборатории, действительно ли выбранный слой является исходными counts."
                        )
        else:
            result["matrix_validation"] = "not_run_in_preview"

        if cell_type_column:
            if cell_type_column not in obj.obs.columns:
                raise ValueError(f"В H5AD отсутствует колонка типа клеток «{cell_type_column}».")
            cell_types = obj.obs[cell_type_column].astype("string").str.strip()
            if cell_types.isna().any() or (cell_types == "").any():
                raise ValueError("В выбранной колонке типов клеток есть пустые значения.")
            counts = cell_types.value_counts(dropna=False).to_dict()
            result["cell_type_column"] = cell_type_column
            result["cell_types"] = [
                {"cell_type": str(name), "cell_count": int(count)}
                for name, count in counts.items()
            ]
        else:
            result["cell_type_column"] = None
            result["cell_types"] = []

        result["note"] = (
            f"Проверены структура и конечность/неотрицательность выбранной матрицы {matrix_source}. "
            "Выбор источника и описание шкалы не подтверждают нормализацию или биологическую совместимость."
        )
        return result
    finally:
        if obj is not None:
            try:
                obj.file.close()
            except Exception:
                pass


def canonical_result_fingerprint(
    run_metadata: dict[str, Any],
    model_gene_rows: list[dict[str, Any]],
    decoder_rows: list[dict[str, Any]],
) -> str:
    """Return a stable SHA-256 over the exact run metadata and persisted result rows."""
    canonical = {
        "run_metadata": run_metadata,
        "model_gene_rows": sorted(
            model_gene_rows,
            key=lambda row: json.dumps(row, sort_keys=True, ensure_ascii=False, default=str),
        ),
        "decoder_rows": sorted(
            decoder_rows,
            key=lambda row: json.dumps(row, sort_keys=True, ensure_ascii=False, default=str),
        ),
    }
    payload = json.dumps(
        canonical,
        sort_keys=True,
        ensure_ascii=False,
        separators=(",", ":"),
        default=str,
    ).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def validations_are_current(
    validations: list[dict[str, Any]],
    current_result_sha256: str,
) -> bool:
    """Fail closed unless four distinct, discrepancy-free validators cover this exact result hash."""
    if not re.fullmatch(r"[0-9a-f]{64}", current_result_sha256 or ""):
        return False
    expected = {
        ("parser_consistency", 1),
        ("parser_consistency", 2),
        ("decoder_consistency", 1),
        ("decoder_consistency", 2),
    }
    if len(validations) != 4:
        return False

    observed: set[tuple[str, int]] = set()
    versions: dict[str, set[str]] = {"parser_consistency": set(), "decoder_consistency": set()}
    implementations: dict[str, set[str]] = {"parser_consistency": set(), "decoder_consistency": set()}

    for row in validations:
        kind = str(row.get("validation_kind") or "")
        try:
            round_number = int(row.get("validation_round"))
        except (TypeError, ValueError):
            return False
        key = (kind, round_number)
        if key not in expected or key in observed:
            return False
        observed.add(key)

        discrepancies = row.get("discrepancies")
        if row.get("status") != "passed" or discrepancies != []:
            return False

        checks = row.get("checks")
        if not isinstance(checks, dict):
            return False
        if checks.get("independent") is not True:
            return False
        if checks.get("result_sha256") != current_result_sha256:
            return False

        validator_version = str(row.get("validator_version") or "").strip()
        validator_sha256 = str(checks.get("validator_sha256") or "")
        if not validator_version or not re.fullmatch(r"[0-9a-f]{64}", validator_sha256):
            return False
        versions[kind].add(validator_version)
        implementations[kind].add(validator_sha256)

    if observed != expected:
        return False
    return all(
        len(versions[kind]) == 2 and len(implementations[kind]) == 2
        for kind in versions
    )
