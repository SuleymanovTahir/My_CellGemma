from __future__ import annotations

import gzip
import hashlib
import math
import re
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


def validate_10x_files(matrix_path: Path, features_path: Path, barcodes_path: Path) -> dict[str, Any]:
    """Stream-check a 10x MatrixMarket file without loading the expression matrix into RAM."""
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

        observed_nnz = 0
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
                value = 1.0 if numeric_type == "pattern" else float(fields[2])
            except ValueError as exc:
                raise ValueError(f"Некорректное числовое значение matrix.mtx около строки {line_number}.") from exc
            if not (1 <= row_index <= n_features and 1 <= column_index <= n_barcodes):
                raise ValueError(f"Индекс за пределами матрицы около строки {line_number}.")
            if not math.isfinite(value) or value < 0:
                raise ValueError(f"Найдено отрицательное или нечисловое значение около строки {line_number}.")
            observed_nnz += 1

        if observed_nnz != declared_nnz:
            raise ValueError(
                f"В matrix.mtx указано {declared_nnz} записей, но прочитано {observed_nnz}."
            )

    return {
        "genes_or_features": n_features,
        "cells": n_barcodes,
        "nonzero_entries": declared_nnz,
        "matrix_format": "MatrixMarket coordinate general",
        "features_unique": True,
        "barcodes_unique": True,
        "feature_types": feature_types,
        "matrix_stream_check": "passed",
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
    frame = read_annotation_frame(data, filename)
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
    scan_matrix: bool = True,
) -> dict[str, Any]:
    """Inspect H5AD metadata and scan X in row blocks; never infer normalization or biology."""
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
        if not obj.var_names.is_unique:
            raise ValueError("В H5AD повторяются идентификаторы генов/признаков (var_names).")

        obs_columns = [str(column) for column in obj.obs.columns]
        result: dict[str, Any] = {
            "cells": int(obj.n_obs),
            "genes_or_features": int(obj.n_vars),
            "cell_metadata_columns": obs_columns,
            "gene_metadata_columns": [str(column) for column in obj.var.columns],
            "matrix_layers": [str(name) for name in obj.layers.keys()],
            "raw_section_present": obj.raw is not None,
            "matrix_validation": "passed",
        }

        if scan_matrix:
            for start in range(0, int(obj.n_obs), 512):
                block = obj.X[start : min(start + 512, int(obj.n_obs))]
                values = block.data if sparse.issparse(block) else np.asarray(block)
                if values.size and not np.isfinite(values).all():
                    raise ValueError("В матрице H5AD обнаружены NaN или бесконечные значения.")
                if values.size and (values < 0).any():
                    raise ValueError("В матрице H5AD обнаружены отрицательные значения.")
        else:
            result["matrix_validation"] = "not_run_in_preview"

        if cell_type_column:
            if cell_type_column not in obj.obs.columns:
                raise ValueError(f"В H5AD отсутствует колонка типа клеток «{cell_type_column}».")
            cell_types = obj.obs[cell_type_column].astype("string")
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
            "Проверены структура, уникальность идентификаторов, конечность и неотрицательность X. "
            "Raw counts, нормализация и биологическая совместимость автоматически не подтверждаются."
        )
        return result
    finally:
        if obj is not None:
            try:
                obj.file.close()
            except Exception:
                pass
