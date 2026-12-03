from __future__ import annotations
import csv, hashlib, json, re, sys, unittest
from pathlib import Path
import anndata as ad
import numpy as np
from scipy.io import mmread

PROJECT_ROOT=Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path: sys.path.insert(0,str(PROJECT_ROOT))
from cellgemma_local_core import canonical_result_fingerprint, inspect_h5ad, validate_10x_files, validate_cell_annotations

FIXTURE=Path(__file__).resolve().parent/"fixtures"/"synthetic_cellgemma"
def sha(path):
 d=hashlib.sha256()
 with path.open("rb") as f:
  for b in iter(lambda:f.read(1024*1024),b""): d.update(b)
 return d.hexdigest()

def parse_mock(text, allowed):
 rows=[]; ranks={"+":0,"-":0}
 for token in text.split():
  m=re.fullmatch(r"([+-])([A-Z0-9][A-Z0-9.-]*)",token)
  if not m: raise AssertionError(f"Malformed token: {token}")
  sign,gene=m.groups()
  if gene not in allowed: raise AssertionError(f"Unknown gene: {gene}")
  ranks[sign]+=1
  rows.append({"gene_symbol":gene,"model_sign":sign,"model_rank":ranks[sign]})
 return rows

class SyntheticFixtureTests(unittest.TestCase):
 @classmethod
 def setUpClass(cls):
  cls.manifest=json.loads((FIXTURE/"fixture_manifest.json").read_text(encoding="utf-8"))
  cls.mock=json.loads((FIXTURE/"mock_model_cases.json").read_text(encoding="utf-8"))
  cls.matrix=FIXTURE/"10x"/"matrix.mtx"
  cls.features=FIXTURE/"10x"/"features.tsv"
  cls.barcodes=FIXTURE/"10x"/"barcodes.tsv"
  cls.annotations=FIXTURE/"10x"/"cell_annotations.csv"
  cls.h5ad=FIXTURE/"h5ad"/"SYNTH-CG-001.h5ad"

 def test_file_checksums_and_sizes(self):
  for rel,expected in self.manifest["files"].items():
   p=FIXTURE/rel
   self.assertTrue(p.is_file(),rel)
   self.assertEqual(p.stat().st_size,expected["size_bytes"],rel)
   self.assertEqual(sha(p),expected["sha256"],rel)

 def test_10x_matrix_and_annotations(self):
  info=validate_10x_files(self.matrix,self.features,self.barcodes,matrix_scale="raw_umi_counts")
  self.assertEqual(info["cells"],12)
  self.assertEqual(info["genes_or_features"],40)
  self.assertEqual(info["nonzero_entries"],self.manifest["matrix_nonzero_entries"])
  with self.barcodes.open(encoding="utf-8") as f: barcodes=[x.strip() for x in f if x.strip()]
  ann=validate_cell_annotations(self.annotations.read_bytes(),self.annotations.name,"barcode","cell_type",barcodes)
  self.assertEqual(ann["cells_annotated"],12)
  self.assertEqual({x["cell_type"]:x["cell_count"] for x in ann["cell_types"]},self.manifest["cell_type_counts"])

 def test_h5ad_reads_and_matches_10x_transpose(self):
  result=inspect_h5ad(self.h5ad,"cell_type",matrix_source="X",scan_matrix=True,matrix_scale="raw_umi_counts")
  self.assertEqual((result["cells"],result["genes_or_features"]),(12,40))
  self.assertEqual(result["matrix_validation"],"passed")
  a=ad.read_h5ad(self.h5ad)
  tenx=mmread(self.matrix).toarray().T
  np.testing.assert_array_equal(np.asarray(a.X),tenx)
  self.assertEqual(list(map(str,a.obs_names)),self.manifest["barcodes"])
  self.assertEqual(list(map(str,a.var_names)),self.manifest["gene_symbols"])

 def test_h5ad_cell_types_match_10x_annotation(self):
  a=ad.read_h5ad(self.h5ad)
  with self.annotations.open(encoding="utf-8",newline="") as f: rows=list(csv.DictReader(f))
  mapping={x["barcode"]:x["cell_type"] for x in rows}
  self.assertEqual(len(mapping),12)
  for barcode,cell_type in zip(map(str,a.obs_names),a.obs["cell_type"].astype(str)):
   self.assertEqual(mapping[barcode],cell_type)

 def test_mock_cases_are_not_real_predictions_and_do_not_cross_conditions(self):
  self.assertIs(self.mock["fixture_only"],True)
  self.assertIn("NOT CellGemma inference",self.mock["warning"])
  allowed=set(self.manifest["gene_symbols"]); fingerprints={}
  for case in self.mock["cases"]:
   rows=parse_mock(case["mock_response"],allowed)
   up=[x["gene_symbol"] for x in rows if x["model_sign"]=="+"]
   down=[x["gene_symbol"] for x in rows if x["model_sign"]=="-"]
   self.assertEqual(up,case["expected_up_genes"])
   self.assertEqual(down,case["expected_down_genes"])
   identity={
    "condition_key":case["condition_key"],"compound_name":case["compound_name"],
    "smiles":case["smiles"],"concentration_value":case["concentration_value"],
    "concentration_unit":case["concentration_unit"],
    "dataset_sha256":self.manifest["files"]["h5ad/SYNTH-CG-001.h5ad"]["sha256"],
   }
   fingerprints[case["condition_key"]]=canonical_result_fingerprint(identity,rows,[])
  self.assertEqual(len(set(fingerprints.values())),len(self.mock["cases"]))
  first=self.mock["cases"][0]
  changed={
   "condition_key":self.mock["cases"][1]["condition_key"],
   "compound_name":self.mock["cases"][1]["compound_name"],
   "smiles":self.mock["cases"][1]["smiles"],
   "concentration_value":self.mock["cases"][1]["concentration_value"],
   "concentration_unit":self.mock["cases"][1]["concentration_unit"],
   "dataset_sha256":self.manifest["files"]["h5ad/SYNTH-CG-001.h5ad"]["sha256"],
  }
  first_rows=parse_mock(first["mock_response"],allowed)
  self.assertNotEqual(canonical_result_fingerprint(changed,first_rows,[]),fingerprints[first["condition_key"]])

if __name__=="__main__": unittest.main()
