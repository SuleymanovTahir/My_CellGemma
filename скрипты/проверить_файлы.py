#!/usr/bin/env python3
"""Локальная проверка входных файлов. Не запускает CellGemma и не интерпретирует анализы."""

from __future__ import annotations

import csv
import json
from datetime import datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
DATA_ROOT = ROOT / "Мои_данные"
CLINICAL_DIR = DATA_ROOT / "1_Медицинские_анализы_и_заключения"
CELL_DIR = DATA_ROOT / "2_Данные_о_клетках_scRNA-seq"
OUTPUT_DIR = DATA_ROOT / "3_Отчёты_программы"

TEXT_DOCUMENTS = {".pdf", ".docx", ".xlsx", ".xlsm", ".csv", ".txt", ".tsv", ".md"}
IMAGE_FILES = {".jpg", ".jpeg", ".png", ".tif", ".tiff", ".bmp"}
TENX_COMPONENTS = {
    "matrix": {"matrix.mtx", "matrix.mtx.gz"},
    "features": {"features.tsv", "features.tsv.gz", "genes.tsv", "genes.tsv.gz"},
    "barcodes": {"barcodes.tsv", "barcodes.tsv.gz"},
}


def human_size(size: int) -> str:
    units = ("Б", "КБ", "МБ", "ГБ")
    value = float(size)
    for unit in units:
        if value < 1024 or unit == "ГБ":
            return f"{value:.1f} {unit}"
        value /= 1024
    return f"{size} Б"


def inspect_h5ad(path: Path) -> dict[str, Any]:
    try:
        import anndata as ad
    except ImportError:
        return {
            "status": "Не удалось прочитать технические сведения",
            "note": "Не установлен пакет anndata. Переустанови зависимости командой из инструкции.",
        }

    obj = None
    try:
        obj = ad.read_h5ad(path, backed="r")
        return {
            "status": "Технические сведения прочитаны",
            "cells": int(obj.n_obs),
            "genes_or_features": int(obj.n_vars),
            "cell_metadata_columns": [str(x) for x in obj.obs.columns],
            "gene_metadata_columns": [str(x) for x in obj.var.columns],
            "matrix_layers": [str(x) for x in obj.layers.keys()],
            "raw_section_present": obj.raw is not None,
            "warning": "Название слоя не доказывает, что это исходные UMI counts. Это нужно подтвердить у лаборатории.",
        }
    except Exception as exc:
        return {"status": "Не удалось прочитать H5AD", "note": f"{type(exc).__name__}: {exc}"}
    finally:
        if obj is not None:
            try:
                obj.file.close()
            except Exception:
                pass


def classify_file(path: Path, base: Path) -> dict[str, Any]:
    name = path.name.lower()
    suffix = path.suffix.lower()
    relative = str(path.relative_to(base))
    if suffix == ".h5ad":
        category = "Данные об отдельных клетках (H5AD)"
    elif name in TENX_COMPONENTS["matrix"]:
        category = "Часть набора 10x: матрица"
    elif name in TENX_COMPONENTS["features"]:
        category = "Часть набора 10x: список генов"
    elif name in TENX_COMPONENTS["barcodes"]:
        category = "Часть набора 10x: список клеток"
    elif suffix == ".h5":
        category = "Файл H5: требуется уточнить у лаборатории"
    elif suffix in TEXT_DOCUMENTS or suffix in IMAGE_FILES:
        category = "Медицинский или сопроводительный документ"
    else:
        category = "Другой файл; назначение нужно уточнить"
    return {
        "file": relative,
        "size_bytes": path.stat().st_size,
        "category": category,
    }


def tenx_inventory(files: list[Path]) -> list[dict[str, Any]]:
    folders = sorted({p.parent for p in files})
    found: list[dict[str, Any]] = []
    for folder in folders:
        names = {p.name.lower() for p in folder.iterdir() if p.is_file()}
        present = {
            part: bool(variants & names)
            for part, variants in TENX_COMPONENTS.items()
        }
        if any(present.values()):
            found.append({
                "folder": str(folder.relative_to(CELL_DIR)),
                "matrix_found": present["matrix"],
                "features_found": present["features"],
                "barcodes_found": present["barcodes"],
                "complete_set": all(present.values()),
            })
    return found


def extract_document(path: Path) -> tuple[str, str]:
    suffix = path.suffix.lower()
    if suffix == ".pdf":
        from pypdf import PdfReader
        reader = PdfReader(str(path))
        chunks = []
        for index, page in enumerate(reader.pages, start=1):
            chunks.append(f"--- Страница {index} ---\n{page.extract_text() or ''}")
        text = "\n\n".join(chunks)
        return text, "Текст извлечён" if text.strip() else "Текст не найден: возможно, PDF является сканом"
    if suffix == ".docx":
        from docx import Document
        doc = Document(path)
        chunks = [p.text for p in doc.paragraphs if p.text.strip()]
        for table in doc.tables:
            for row in table.rows:
                chunks.append(" | ".join(cell.text.replace("\n", " / ") for cell in row.cells))
        return "\n".join(chunks), "Текст извлечён"
    if suffix in {".xlsx", ".xlsm"}:
        from openpyxl import load_workbook
        workbook = load_workbook(path, read_only=True, data_only=True)
        chunks = []
        try:
            for sheet in workbook.worksheets:
                chunks.append(f"--- Лист: {sheet.title} ---")
                for row in sheet.iter_rows(values_only=True):
                    values = ["" if value is None else str(value) for value in row]
                    if any(values):
                        chunks.append(" | ".join(values))
        finally:
            workbook.close()
        return "\n".join(chunks), "Текст извлечён"
    if suffix == ".csv":
        with path.open(encoding="utf-8-sig", newline="") as file:
            return "\n".join(" | ".join(row) for row in csv.reader(file)), "Текст извлечён"
    if suffix in {".txt", ".tsv", ".md"}:
        return path.read_text(encoding="utf-8-sig", errors="replace"), "Текст извлечён"
    return "", "Этот формат не читается; оригинал сохранён"


def write_reports() -> None:
    for folder in (CLINICAL_DIR, CELL_DIR, OUTPUT_DIR):
        folder.mkdir(parents=True, exist_ok=True)

    clinical_files = sorted(p for p in CLINICAL_DIR.rglob("*") if p.is_file() and not p.name.startswith("."))
    cell_files = sorted(p for p in CELL_DIR.rglob("*") if p.is_file() and not p.name.startswith("."))
    all_files = clinical_files + cell_files

    inventory = []
    for path in clinical_files:
        inventory.append(classify_file(path, CLINICAL_DIR))
    for path in cell_files:
        inventory.append(classify_file(path, CELL_DIR))

    h5ad_details = []
    for path in cell_files:
        if path.suffix.lower() == ".h5ad":
            h5ad_details.append({
                "file": str(path.relative_to(CELL_DIR)),
                **inspect_h5ad(path),
            })

    tenx_sets = tenx_inventory(cell_files)

    extracted_blocks = [
        "ТЕКСТ ИЗ ДОКУМЕНТОВ — ЭТО НЕ МЕДИЦИНСКОЕ ЗАКЛЮЧЕНИЕ",
        "Файлы обработаны локально на этом компьютере. Ничего не отправлялось в интернет.",
        "Для сканированных PDF и фотографий распознавание текста пока не выполняется.",
        "",
    ]
    extracted_count = 0
    for path in clinical_files:
        if path.suffix.lower() not in TEXT_DOCUMENTS:
            continue
        try:
            content, status = extract_document(path)
        except Exception as exc:
            content, status = "", f"Ошибка чтения: {type(exc).__name__}: {exc}"
        extracted_blocks.extend([
            "\n" + "=" * 72,
            f"ФАЙЛ: {path.relative_to(CLINICAL_DIR)}",
            f"СТАТУС: {status}",
            "=" * 72,
            content or "[Текст не извлечён. Посмотри исходный документ.]",
        ])
        extracted_count += 1

    (OUTPUT_DIR / "3_Текст_из_медицинских_документов.txt").write_text(
        "\n".join(extracted_blocks), encoding="utf-8"
    )

    details = {
        "created_local": datetime.now().astimezone().isoformat(timespec="seconds"),
        "file_count": len(all_files),
        "clinical_document_count": len(clinical_files),
        "cell_data_file_count": len(cell_files),
        "files": inventory,
        "h5ad_technical_details": h5ad_details,
        "tenx_sets": tenx_sets,
        "text_documents_processed": extracted_count,
        "cellgemma_inference_run": False,
        "treatment_recommendation_generated": False,
    }
    (OUTPUT_DIR / "2_Технические_сведения.json").write_text(
        json.dumps(details, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    report_lines = [
        "# Что найдено",
        "",
        f"Дата проверки: {details['created_local']}",
        f"Медицинских документов: {len(clinical_files)}",
        f"Файлов с данными отдельных клеток: {len(cell_files)}",
        "",
        "## Найденные файлы",
    ]
    if inventory:
        for item in inventory:
            report_lines.append(
                f"- {item['file']} — {item['category']} ({human_size(item['size_bytes'])})"
            )
    else:
        report_lines.append("Файлы пока не найдены. Скопируй их в папки 1 и 2 внутри «Мои_данные».")

    report_lines.extend(["", "## Файлы с данными отдельных клеток"])
    if h5ad_details:
        for item in h5ad_details:
            report_lines.append(f"- **{item['file']}**: {item['status']}")
            if "cells" in item:
                report_lines.append(f"  - Клеток: {item['cells']}; генов/признаков: {item['genes_or_features']}")
                report_lines.append(f"  - Поля с описанием клеток: {', '.join(item['cell_metadata_columns']) or 'не указаны'}")
                report_lines.append(f"  - Примечание: {item['warning']}")
            elif "note" in item:
                report_lines.append(f"  - {item['note']}")
    else:
        report_lines.append("Файл H5AD не найден.")

    if tenx_sets:
        report_lines.extend(["", "## Комплекты 10x"])
        for item in tenx_sets:
            status = "все три основные части найдены" if item["complete_set"] else "комплект неполный"
            report_lines.append(f"- Папка {item['folder']}: {status}.")
            report_lines.append(
                f"  - Матрица: {'есть' if item['matrix_found'] else 'нет'}; "
                f"список генов: {'есть' if item['features_found'] else 'нет'}; "
                f"список клеток: {'есть' if item['barcodes_found'] else 'нет'}."
            )

    report_lines.extend([
        "",
        "## Что означает этот результат",
        "- Это только проверка файлов и чтение части технических сведений.",
        "- CellGemma на этих данных не запускалась.",
        "- Программа не определяет эффективные препараты и не рекомендует воздействовать на конкретные гены.",
        "- Если файл scRNA-seq отсутствует, уточни у лаборатории, существуют ли уже готовые цифровые данные.",
        "- Сканированные PDF и изображения программа не распознаёт; открой оригинал отдельно.",
        "",
        "Смотри также файл «3_Текст_из_медицинских_документов.txt», если нужно просмотреть извлечённый текст.",
    ])
    (OUTPUT_DIR / "1_Что_найдено.md").write_text(
        "\n".join(report_lines) + "\n", encoding="utf-8"
    )

    print("Проверка завершена.")
    print(f"Найдено файлов: {len(all_files)}")
    print(f"Отчёт: {OUTPUT_DIR / '1_Что_найдено.md'}")
    print("Важно: CellGemma не запускалась; создана только инвентаризация файлов.")


if __name__ == "__main__":
    write_reports()
