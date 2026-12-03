from __future__ import annotations
import csv, hashlib, json
from pathlib import Path
import anndata as ad
import numpy as np
import pandas as pd
from scipy import sparse
from scipy.io import mmwrite

ROOT = Path(__file__).resolve().parent / "fixtures" / "synthetic_cellgemma"
GENES = "ACTB GAPDH B2M RPLP0 HSPA5 MDM2 TP53 HSP90B1 CALR SMAD3 PDIA4 CA12 FNDC3B AREG PTPRJ PABPC1 SPTBN1 SOD2 PTK2 MYC JUN FOS CD3D CD3E IL7R CCL5 NKG7 MS4A1 CD79A MZB1 CD74 HLA-DRA LST1 FCGR3A LYZ S100A8 S100A9 FCN1 EPCAM KRT8".split()
TYPES = ["T_cell", "B_cell", "Monocyte", "Epithelial_cell"]
BARCODES = [f"SYNTH_AAAC{i:04d}-1" for i in range(1, 13)]
MARKERS = {
 "T_cell": {"CD3D","CD3E","IL7R","CCL5","NKG7"},
 "B_cell": {"MS4A1","CD79A","MZB1","CD74","HLA-DRA"},
 "Monocyte": {"LST1","FCGR3A","LYZ","S100A8","S100A9","FCN1"},
 "Epithelial_cell": {"EPCAM","KRT8"},
}
HOUSEKEEPING = {"ACTB","GAPDH","B2M","RPLP0"}

def sha256(path):
 d=hashlib.sha256()
 with path.open("rb") as f:
  for block in iter(lambda:f.read(1024*1024),b""): d.update(block)
 return d.hexdigest()

def write(path, text):
 path.parent.mkdir(parents=True,exist_ok=True)
 path.write_text(text,encoding="utf-8",newline="")

def main():
 ROOT.mkdir(parents=True,exist_ok=True)
 tenx=ROOT/"10x"; hdir=ROOT/"h5ad"
 tenx.mkdir(exist_ok=True); hdir.mkdir(exist_ok=True)
 X=np.zeros((12,40),dtype=np.int32)
 cts=[TYPES[i//3] for i in range(12)]
 for ci,ct in enumerate(cts):
  for gi,g in enumerate(GENES):
   v=(gi*7+ci*11+13)%13
   if g in HOUSEKEEPING: v+=12+(ci%3)
   if g in MARKERS[ct]: v+=25+((ci+gi)%17)
   X[ci,gi]=v
 ids=[f"SYNTH_GENE_{i:05d}" for i in range(1,41)]
 obs=pd.DataFrame({
  "cell_type":pd.Categorical(cts,categories=TYPES),
  "donor_id":[f"SYNTH_DONOR_{i//3+1:02d}" for i in range(12)],
  "sample_condition":["untreated_vehicle_control"]*12,
  "replicate":[f"R{i%3+1}" for i in range(12)],
 },index=pd.Index(BARCODES,name="barcode"))
 var=pd.DataFrame({"gene_id":ids,"feature_type":["Gene Expression"]*40},index=pd.Index(GENES,name="gene_symbol"))
 adata=ad.AnnData(X=X.copy(),obs=obs,var=var)
 adata.uns["fixture_metadata"]={"fixture_id":"SYNTH-CG-001","synthetic_only":True,"biological_measurements":False,"generator":"CellGemma synthetic fixture generator v1"}
 h5=hdir/"SYNTH-CG-001.h5ad"; adata.write_h5ad(h5,compression="gzip")
 mmwrite(tenx/"matrix.mtx",sparse.coo_matrix(X.T),field="integer")
 write(tenx/"features.tsv","".join(f"{i}\t{g}\tGene Expression\n" for i,g in zip(ids,GENES)))
 write(tenx/"barcodes.tsv","".join(x+"\n" for x in BARCODES))
 with (tenx/"cell_annotations.csv").open("w",encoding="utf-8",newline="") as f:
  w=csv.writer(f); w.writerow(["barcode","cell_type","donor_id","sample_condition","replicate"])
  for i,(b,t) in enumerate(zip(BARCODES,cts)): w.writerow([b,t,f"SYNTH_DONOR_{i//3+1:02d}","untreated_vehicle_control",f"R{i%3+1}"])
 cases={
  "fixture_only":True,
  "warning":"Deterministic mock strings, NOT CellGemma inference or biological evidence. Concentrations are software-test labels, not clinical doses or measured conditions.",
  "cases":[
   {"condition_key":"SYNTH-CAFFEINE-0.5-uM","compound_name":"Caffeine","smiles":"Cn1c(=O)c2c(ncn2C)n(C)c1=O","concentration_value":0.5,"concentration_unit":"uM","mock_response":"+HSPA5 -MDM2 +SOD2","expected_up_genes":["HSPA5","SOD2"],"expected_down_genes":["MDM2"],"expected_finish_reason":"stop"},
   {"condition_key":"SYNTH-ASPIRIN-1.0-uM","compound_name":"Aspirin","smiles":"CC(=O)Oc1ccccc1C(=O)O","concentration_value":1.0,"concentration_unit":"uM","mock_response":"-HSPA5 +MDM2 -SOD2","expected_up_genes":["MDM2"],"expected_down_genes":["HSPA5","SOD2"],"expected_finish_reason":"stop"}
  ]}
 (ROOT/"mock_model_cases.json").write_text(json.dumps(cases,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
 write(ROOT/"LAB_METADATA_FOR_UPLOAD.md", """# Синтетические значения лабораторной формы

ВНИМАНИЕ: искусственный набор для тестирования программного обеспечения. Не лабораторные измерения, не данные пациента и не основание для биологических выводов.

| Поле | Значение |
|---|---|
| Образец | SYNTH-CG-001 — synthetic mixed-cell control |
| Организм | Homo sapiens (только условные gene symbols) |
| Ткань | Synthetic mixed-cell fixture |
| Шкала | Raw UMI / counts (искусственные целые числа) |
| Метод лаборатории | Не применимо: сгенерировано кодом, не лабораторией; не реальный 10x запуск |
| Обработка | Synthetic generator v1; int32 counts; лабораторные QC, normalization, log1p и batch correction не выполнялись |
| Контроль | Synthetic untreated_vehicle_control; 12 искусственных клеток |

H5AD: выбрать obs column cell_type и матрицу X. 10x: загрузить matrix.mtx, features.tsv, barcodes.tsv, cell_annotations.csv; выбрать barcode и cell_type. Это только тест загрузчика.
""")
 write(ROOT/"MODEL_VALIDATION_PLAN.md", """# Проверка CellGemma и защита от смешивания условий

CellGemma не содержит встроенного независимого механизма, подтверждающего биологическую истинность собственного нового ответа. Она выдаёт ранжированный список +GENE/-GENE; числовую реконструкцию делает отдельный dataset-specific ExpressionDecoder.

Техническая проверка должна быть разделена на уровни:
1. Проверка H5AD/10x, barcode, gene IDs, matrix shape, конечных/неотрицательных counts и SHA-256.
2. Независимое повторение preprocessing, gene mapping, normalization, Source и Mean Global.
3. Сохранение model ID/revision, prompt и hash, точных drug/SMILES/concentration, sampling settings, seed, raw response, tokens и finish_reason. Независимый parser повторяет гены/знаки/ранги. finish_reason=length означает неполный ответ.
4. Проверка decoder compatibility с assay, cell context, preprocessing и normalization; независимое повторение numeric reconstruction и сверка по gene ID.

Биологическая точность проверяется только на независимых matched control/treated данных того же контекста и assay, желательно с репликатами. Можно заранее определить Pearson/Spearman, MAE/RMSE, sign agreement и precision/recall по top-DEGs. Без такого эталона нельзя указывать достоверную вероятность/уверенность или эффективность препарата.

Каждая комбинация препарат/концентрация должна иметь отдельные condition_id и run_id. Fingerprints должны включать dataset, selected cell type, exact compound, canonical SMILES, numeric concentration + unit, model/prompt/decoder revisions. Ответ записывается только в свой run; тест меняет только SMILES/concentration и проверяет, что fingerprint меняется.

Mock cases в этой папке — только программные заглушки, не результаты CellGemma, не лабораторные данные и не клинические дозы. Synthetic H5AD/10x проверяют чтение структуры, но не биологию.
""")
 write(ROOT/"README.md", """# CellGemma synthetic input fixtures

H5AD и полный 10x набор — два представления одной искусственной матрицы. 12 клеток (по 3 T_cell, B_cell, Monocyte, Epithelial_cell), 40 gene symbols. IDs SYNTH_GENE_* искусственные, не Ensembl.

- h5ad/SYNTH-CG-001.h5ad: X, cells × genes, тип клетки в obs.
- 10x/matrix.mtx: genes × cells; features.tsv и barcodes.tsv.
- 10x/cell_annotations.csv: barcode-to-cell_type.
- LAB_METADATA_FOR_UPLOAD.md: значения синтетической формы.
- fixture_manifest.json: dimensions, counts, checksums.
- mock_model_cases.json: две тестовые заглушки для проверки привязки к compound/SMILES/concentration; это НЕ ответы модели.

Тесты проверяют H5AD AnnData reader, эквивалентность X и 10x после транспонирования, annotation matching, MatrixMarket QC, checksums и отдельные fingerprints для разных mock conditions. Production inference остаётся выключен; не выдавать fixtures за биологические входы или результаты.
""")
 paths=[h5,tenx/"matrix.mtx",tenx/"features.tsv",tenx/"barcodes.tsv",tenx/"cell_annotations.csv",ROOT/"LAB_METADATA_FOR_UPLOAD.md",ROOT/"MODEL_VALIDATION_PLAN.md",ROOT/"README.md",ROOT/"mock_model_cases.json"]
 manifest={
  "fixture_id":"SYNTH-CG-001","synthetic_only":True,"biological_measurements":False,
  "matrix_scale":"raw_umi_counts_synthetic_integers","cells":12,"genes":40,
  "matrix_nonzero_entries":int(np.count_nonzero(X)),
  "h5ad_shape_cells_by_genes":[12,40],"tenx_shape_genes_by_cells":[40,12],
  "cell_type_counts":{t:cts.count(t) for t in TYPES},"barcodes":BARCODES,"gene_symbols":GENES,
  "count_matrix_transpose_equivalent":True,
  "control_sample_available":True,"control_sample_description":"Synthetic untreated vehicle control, not laboratory data.",
  "files":{str(p.relative_to(ROOT)):{"size_bytes":p.stat().st_size,"sha256":sha256(p)} for p in paths},
  "scientific_limitations":["Synthetic integer counts are not lab measurements.","No experimental QC, normalization or decoder compatibility was performed.","Not valid patient data or validated scientific input."]
 }
 (ROOT/"fixture_manifest.json").write_text(json.dumps(manifest,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
 print(f"Generated fixtures: 12 cells, 40 genes, {manifest['matrix_nonzero_entries']} nonzero entries at {ROOT}")

if __name__=="__main__": main()
