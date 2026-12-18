# Standardized rate validation report - run 20261204-100735

Snapshot date: 2026-12-04   Extraction timestamp: 2026-12-04T10:09:06

Every rate comes from this one stored Live run. Nothing is averaged, interpolated, extrapolated or copied from Raw / reference data.

## Per bank and deposit type

| Bank | Type | Original records | Cells with a rate | N/A cells | Rate type | Business confirmation |
|---|---|---|---|---|---|---|
| Sberbank | callable | 60 | 120/132 | 12 | Older rate carried forward - Live extraction PENDING (page not reachable from this network) | YES |
| AU SFB | callable | 276 | 121/132 | 11 | Official corporate rate | no |
| Axis | callable | 144 | 121/132 | 11 | Official corporate rate | no |
| Bank of Baroda | callable | 179 | 103/132 | 29 | Official corporate rate | no |
| Bank of Maharashtra | callable | 72 | 121/132 | 11 | Official corporate rate | no |
| Canara | callable | 165 | 121/132 | 11 | Official corporate rate | no |
| HDFC | callable | 187 | 110/132 | 22 | Bulk-deposit table used as proxy - business confirmation needed | YES |
| HSBC | callable | 494 | 99/132 | 33 | Bulk-deposit table used as proxy - business confirmation needed | YES |
| ICICI | callable | 113 | 132/132 | 0 | Official corporate rate | no |
| IDFC FIRST | callable | 119 | 121/132 | 11 | Official corporate rate | no |
| IndusInd | callable | 209 | 121/132 | 11 | Official corporate rate | no |
| Kotak Mahindra | callable | 113 | 101/132 | 31 | Official corporate rate | no |
| PNB | callable | 90 | 99/132 | 33 | Official corporate rate | no |
| Punjab & Sind | callable | 96 | 121/132 | 11 | Official corporate rate | no |
| RBL | callable | 230 | 121/132 | 11 | Official corporate rate | no |
| SBI | callable | 89 | 121/132 | 11 | Official corporate rate | no |
| Sberbank | noncallable | 0 | 0/132 | 132 | - | no |
| AU SFB | noncallable | 276 | 121/132 | 11 | Official corporate rate | no |
| Axis | noncallable | 128 | 99/132 | 33 | Official corporate rate | no |
| Bank of Baroda | noncallable | 82 | 37/132 | 95 | Official corporate rate | no |
| Bank of Maharashtra | noncallable | 40 | 72/132 | 60 | Official corporate rate | no |
| Canara | noncallable | 132 | 99/132 | 33 | Official corporate rate | no |
| HDFC | noncallable | 0 | 0/132 | 132 | - | no |
| HSBC | noncallable | 336 | 77/132 | 55 | Bulk-deposit table used as proxy - business confirmation needed | YES |
| ICICI | noncallable | 104 | 121/132 | 11 | Official corporate rate | no |
| IDFC FIRST | noncallable | 119 | 121/132 | 11 | Official corporate rate | no |
| IndusInd | noncallable | 209 | 121/132 | 11 | Official corporate rate | no |
| Kotak Mahindra | noncallable | 56 | 49/132 | 83 | Official corporate rate | no |
| PNB | noncallable | 45 | 45/132 | 87 | Official corporate rate | no |
| Punjab & Sind | noncallable | 40 | 55/132 | 77 | Official corporate rate | no |
| RBL | noncallable | 230 | 121/132 | 11 | Official corporate rate | no |
| SBI | noncallable | 69 | 75/132 | 57 | Official corporate rate | no |

## Why cells are N/A

- 417 cells: period not published by the bank
- 396 cells: amount not covered by the bank's published table
- 264 cells: this bank does not publish this deposit type
- 81 cells: no published rate for this amount and period together

## Needs business confirmation

- Sberbank (callable): Older rate carried forward - Live extraction PENDING (page not reachable from this network)
- HDFC (callable): Bulk-deposit table used as proxy - business confirmation needed
- HSBC (callable): Bulk-deposit table used as proxy - business confirmation needed
- HSBC (noncallable): Bulk-deposit table used as proxy - business confirmation needed

## Not verified here

- Sberbank's Live page cannot be reached from this network: its Live extraction is pending and must be validated from the office network.
- Rates were stored from the official bank pages by the refresh; re-check them with `python -m src.main verify-sources` before relying on them.
