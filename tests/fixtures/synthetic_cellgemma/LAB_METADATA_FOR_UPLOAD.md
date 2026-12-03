# Синтетические значения лабораторной формы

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
