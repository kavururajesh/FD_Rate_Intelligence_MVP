# Published amount bands by bank (verified against the bank's own page / PDF)

Source: live read of 4 December 2026 (run `20261204-100735`), every table re-checked against the bank's page or PDF by a separate reader. **Sberbank is excluded.** HDFC and HSBC are bulk-deposit proxies.
Callable (early withdrawal allowed) and non-callable (early withdrawal restricted) are separate and never mixed. Amounts in ₹ crore; a band includes its lower limit and excludes its upper limit.
Regenerate: `python -m src.main audit-slabs live`.

## Callable deposits

| Bank | Rates as of | Checked against | Bands | Amount bands published | Periods | Rate range |
|---|---|---|---|---|---|---|
| AU SFB | 2026-12-04 | page | 12 | ₹3–10 Cr · ₹10–15 Cr · ₹15–20 Cr · ₹20–25 Cr · ₹25–35 Cr · ₹35–50 Cr · ₹50–70 Cr · ₹70–95 Cr · ₹95–105 Cr · ₹105–150 Cr · ₹150–200 Cr · ₹200 Cr+ | 23 | 5.50–8.20% |
| Axis | 2026-12-04 | PDF | 8 | ₹3–5 Cr · ₹5–10 Cr · ₹10–25 Cr · ₹25–50 Cr · ₹50–100 Cr · ₹100–200 Cr · ₹200–500 Cr · ₹500 Cr+ | 18 | 3.50–7.78% |
| Bank of Baroda | 2026-12-04 | 2 pages | 15 | ₹3–4 Cr · ₹4–5 Cr · ₹5–6 Cr · ₹6–7 Cr · ₹7–8 Cr · ₹8–9 Cr · ₹9–10 Cr · ₹10–25 Cr · ₹25–50 Cr · ₹50–100 Cr · ₹100–250 Cr · ₹250–500 Cr · ₹500–750 Cr · ₹750–1000 Cr · ₹1000 Cr+ | 14 | 3.50–7.65% |
| Bank of Maharashtra | 2026-12-04 | page | 6 | ₹3–10 Cr · ₹10–20 Cr · ₹20–100 Cr · ₹100–400 Cr · ₹400–2000 Cr · ₹2000 Cr+ | 12 | 2.60–7.55% |
| Canara | 2026-12-04 | page | 11 | ₹3–10 Cr · ₹10–25 Cr · ₹25–50 Cr · ₹50–100 Cr · ₹100–150 Cr · ₹150–200 Cr · ₹200–250 Cr · ₹250–350 Cr · ₹350–500 Cr · ₹500–1000 Cr · ₹1000 Cr+ | 15 | 3.00–7.77% |
| HDFC | 2026-12-04 | page | 11 | ₹5–5.25 Cr · ₹5.25–5.5 Cr · ₹5.5–24.75 Cr · ₹24.75–25 Cr · ₹25–50 Cr · ₹50–100 Cr · ₹100–200 Cr · ₹200–300 Cr · ₹300–400 Cr · ₹400–500 Cr · ₹500 Cr+ | 17 | 3.50–7.55% |
| HSBC | 2026-12-04 | PDF | 19 | ₹3–3.2 Cr · ₹3.2–3.5 Cr · ₹3.5–3.7 Cr · ₹3.7–4 Cr · ₹4–4.5 Cr · ₹4.5–5 Cr · ₹5–6 Cr · ₹6–7.5 Cr · ₹7.5–9 Cr · ₹9–10 Cr · ₹10–20 Cr · ₹20–30 Cr · ₹30–40 Cr · ₹40–50 Cr · ₹50–75 Cr · ₹75–100 Cr · ₹100–200 Cr · ₹200–500 Cr · ₹500 Cr+ | 26 | 2.50–6.00% |
| ICICI | 2026-12-03 | page, all 9 tabs | 9 | < ₹3 Cr · ₹3–5 Cr · ₹5–5.1 Cr · ₹5.1–24.9 Cr · ₹24.9–25 Cr · ₹25–100 Cr · ₹100–250 Cr · ₹250–500 Cr · ₹500 Cr+ | 21 | 2.75–7.35% |
| IDFC FIRST | 2026-12-02 | PDF | 7 | ₹3–10 Cr · ₹10–27.5 Cr · ₹27.5–50 Cr · ₹50–100 Cr · ₹100–200 Cr · ₹200–400 Cr · ₹400 Cr+ | 17 | 5.25–7.25% |
| IndusInd | 2026-12-04 | PDF | 11 | ₹3–5 Cr · ₹5–10 Cr · ₹10–25 Cr · ₹25–50 Cr · ₹50–75 Cr · ₹75–100 Cr · ₹100–150 Cr · ₹150–300 Cr · ₹300–500 Cr · ₹500–1000 Cr · ₹1000 Cr+ | 19 | 5.75–8.10% |
| Kotak Mahindra | 2026-12-04 | page | 6 | ₹3–5 Cr · ₹5–10 Cr · ₹10–25 Cr · ₹25–100 Cr · ₹100–300 Cr · ₹300 Cr+ | 26 | 2.75–7.80% |
| PNB | 2026-12-04 | PDF | 5 | ₹10–25 Cr · ₹25–100 Cr · ₹100–500 Cr · ₹500–1000 Cr · ₹1000 Cr+ | 18 | 6.25–7.63% |
| Punjab & Sind | 2026-12-02 | PDF | 8 | ₹3–5 Cr · ₹5–10 Cr · ₹10–15 Cr · ₹15–25 Cr · ₹25–50 Cr · ₹50–75 Cr · ₹75–300 Cr · ₹300 Cr+ | 12 | 4.85–7.65% |
| RBL | 2026-12-04 | PDF | 10 | ₹3–10 Cr · ₹10–25 Cr · ₹25–50 Cr · ₹50–75 Cr · ₹75–100 Cr · ₹100–150 Cr · ₹150–200 Cr · ₹200–250 Cr · ₹250–500 Cr · ₹500 Cr+ | 23 | 5.75–7.35% |
| SBI | 2026-12-04 | page + 3 PDFs | 6 | ₹3–25 Cr · ₹25–60 Cr · ₹60–100 Cr · ₹100–500 Cr · ₹500–1000 Cr · ₹1000 Cr+ | 20 | 4.25–7.75% |

Every bank publishes this deposit type.

## Non-callable deposits

| Bank | Rates as of | Checked against | Bands | Amount bands published | Periods | Rate range |
|---|---|---|---|---|---|---|
| AU SFB | 2026-12-04 | page | 12 | ₹3–10 Cr · ₹10–15 Cr · ₹15–20 Cr · ₹20–25 Cr · ₹25–35 Cr · ₹35–50 Cr · ₹50–70 Cr · ₹70–95 Cr · ₹95–105 Cr · ₹105–150 Cr · ₹150–200 Cr · ₹200 Cr+ | 23 | 5.50–8.25% |
| Axis | 2026-12-04 | PDF | 8 | ₹3–5 Cr · ₹5–10 Cr · ₹10–25 Cr · ₹25–50 Cr · ₹50–100 Cr · ₹100–200 Cr · ₹200–500 Cr · ₹500 Cr+ | 16 | 4.50–7.97% |
| Bank of Baroda | 2026-12-04 | 2 pages | 15 | ₹3–4 Cr · ₹4–5 Cr · ₹5–6 Cr · ₹6–7 Cr · ₹7–8 Cr · ₹8–9 Cr · ₹9–10 Cr · ₹10–25 Cr · ₹25–50 Cr · ₹50–100 Cr · ₹100–250 Cr · ₹250–500 Cr · ₹500–750 Cr · ₹750–1000 Cr · ₹1000 Cr+ | 6 | 4.60–7.65% |
| Bank of Maharashtra | 2026-12-03 | page | 5 | ₹10–20 Cr · ₹20–100 Cr · ₹100–400 Cr · ₹400–2000 Cr · ₹2000 Cr+ | 8 | 5.10–7.86% |
| Canara | 2026-12-04 | page | 11 | ₹3–10 Cr · ₹10–25 Cr · ₹25–50 Cr · ₹50–100 Cr · ₹100–150 Cr · ₹150–200 Cr · ₹200–250 Cr · ₹250–350 Cr · ₹350–500 Cr · ₹500–1000 Cr · ₹1000 Cr+ | 12 | 4.03–7.90% |
| HSBC | 2026-12-04 | PDF | 16 | ₹3–3.5 Cr · ₹3.5–4 Cr · ₹4–5 Cr · ₹5–6 Cr · ₹6–7.5 Cr · ₹7.5–9 Cr · ₹9–10 Cr · ₹10–20 Cr · ₹20–30 Cr · ₹30–40 Cr · ₹40–50 Cr · ₹50–75 Cr · ₹75–100 Cr · ₹100–200 Cr · ₹200–500 Cr · ₹500 Cr+ | 21 | 3.80–6.05% |
| ICICI | 2026-12-03 | page, all 9 tabs | 8 | ₹3–5 Cr · ₹5–5.1 Cr · ₹5.1–24.9 Cr · ₹24.9–25 Cr · ₹25–100 Cr · ₹100–250 Cr · ₹250–500 Cr · ₹500 Cr+ | 17 | 3.50–7.60% |
| IDFC FIRST | 2026-12-02 | PDF | 7 | ₹3–10 Cr · ₹10–27.5 Cr · ₹27.5–50 Cr · ₹50–100 Cr · ₹100–200 Cr · ₹200–400 Cr · ₹400 Cr+ | 17 | 5.25–7.85% |
| IndusInd | 2026-12-04 | PDF | 11 | ₹3–5 Cr · ₹5–10 Cr · ₹10–25 Cr · ₹25–50 Cr · ₹50–75 Cr · ₹75–100 Cr · ₹100–150 Cr · ₹150–300 Cr · ₹300–500 Cr · ₹500–1000 Cr · ₹1000 Cr+ | 19 | 5.75–8.15% |
| Kotak Mahindra | 2026-12-04 | page | 5 | ₹5–10 Cr · ₹10–25 Cr · ₹25–100 Cr · ₹100–300 Cr · ₹300 Cr+ | 12 | 5.75–7.85% |
| PNB | 2026-12-04 | PDF | 5 | ₹10–25 Cr · ₹25–100 Cr · ₹100–500 Cr · ₹500–1000 Cr · ₹1000 Cr+ | 9 | 6.30–7.68% |
| Punjab & Sind | 2026-12-02 | PDF | 8 | ₹3–5 Cr · ₹5–10 Cr · ₹10–15 Cr · ₹15–25 Cr · ₹25–50 Cr · ₹50–75 Cr · ₹75–300 Cr · ₹300 Cr+ | 5 | 6.25–7.80% |
| RBL | 2026-12-04 | PDF | 10 | ₹3–10 Cr · ₹10–25 Cr · ₹25–50 Cr · ₹50–75 Cr · ₹75–100 Cr · ₹100–150 Cr · ₹150–200 Cr · ₹200–250 Cr · ₹250–500 Cr · ₹500 Cr+ | 23 | 5.75–7.50% |
| SBI | 2026-12-04 | page + 3 PDFs | 6 | ₹3–25 Cr · ₹25–60 Cr · ₹60–100 Cr · ₹100–500 Cr · ₹500–1000 Cr · ₹1000 Cr+ | 16 | 4.95–7.90% |

Not Available (bank publishes no such deposit): HDFC
