#!/usr/bin/env python3
"""Extract searchable text locally. No OCR, diagnosis, upload or treatment advice."""
import csv
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
IN_DIR = ROOT / "analizy" / "input"
OUT = ROOT / "analizy" / "output" / "clinical_documents_for_ai.txt"


def extract(path):
    suffix = path.suffix.lower()
    if suffix == ".pdf":
        from pypdf import PdfReader
        reader = PdfReader(str(path))
        text = "\n\n".join((f"--- Page {i+1} ---\n" + (page.extract_text() or "")) for i, page in enumerate(reader.pages))
        return text, "text_extracted" if text.strip() else "scanned_or_textless_pdf"
    if suffix == ".docx":
        from docx import Document
        doc = Document(path)
        parts = [p.text for p in doc.paragraphs if p.text.strip()]
        for table in doc.tables:
            parts.extend(" | ".join(c.text.replace("\n", " / ") for c in row.cells) for row in table.rows)
        return "\n".join(parts), "text_extracted"
    if suffix in {".xlsx", ".xlsm"}:
        from openpyxl import load_workbook
        wb = load_workbook(path, read_only=True, data_only=True)
        parts = []
        try:
            for ws in wb.worksheets:
                parts.append(f"--- Sheet: {ws.title} ---")
                for row in ws.iter_rows(values_only=True):
                    vals = ["" if v is None else str(v) for v in row]
                    if any(vals):
                        parts.append(" | ".join(vals))
        finally:
            wb.close()
        return "\n".join(parts), "text_extracted"
    if suffix == ".csv":
        with path.open(encoding="utf-8-sig", newline="") as f:
            return "\n".join(" | ".join(row) for row in csv.reader(f)), "text_extracted"
    if suffix in {".txt", ".md", ".tsv"}:
        return path.read_text(encoding="utf-8-sig", errors="replace"), "text_extracted"
    return "", "unsupported"


def main():
    IN_DIR.mkdir(parents=True, exist_ok=True)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    supported = {".pdf", ".docx", ".xlsx", ".xlsm", ".csv", ".txt", ".md", ".tsv"}
    files = sorted(p for p in IN_DIR.rglob("*") if p.is_file() and p.suffix.lower() in supported)
    blocks = ["LOCAL TEXT EXTRACTION — NOT MEDICAL INTERPRETATION", "Files are processed on this computer; nothing is uploaded.", "Scanned PDFs/images are not OCR-processed.", "These documents are not direct CellGemma gene-expression input.", ""]
    for path in files:
        try:
            text, status = extract(path)
        except Exception as exc:
            text, status = "", f"ERROR: {type(exc).__name__}: {exc}"
        blocks += [f"\n{'='*70}\nFILE: {path.relative_to(IN_DIR)}\nSTATUS: {status}\n{'='*70}", text or "[No text extracted; review original file visually.]"]
    OUT.write_text("\n".join(blocks), encoding="utf-8")
    print(f"Обработано файлов: {len(files)}; результат: {OUT}")


if __name__ == "__main__":
    main()
