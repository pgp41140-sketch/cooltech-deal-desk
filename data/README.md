# CoolTech data pack

> **Fictional data, for academic demo only.** CoolTech Engineering is a made-up company. Customer and competitor names are real companies used only as recognisable examples; every price, discount, payment record, churn risk, buyer behaviour and competitor figure in this project is invented and says nothing about those companies.

| File | What it holds |
|---|---|
| policy.md | The rulebook (13 sections, rule IDs POL-x.y). The RAG indexes it. |
| equipment.csv | Equipment list price, cost, min margin, warranty, lead time |
| spares.csv | Spare parts; refrigerant is priced at list inside contracts (POL-5.2) |
| services.csv | Installation, training and AMC tiers (rate per TR per year, response hours) |
| customers.csv | 20 fake accounts: installed base, current AMC, spares spend, payment habits, churn risk |
| competitors.csv | Voltas, Daikin, Blue Star: prices, typical and max discounts, response times |
| buyer_personas.md | Buyer Bot personalities for the demo |

## Formulas (coded in app/tools/pricing_calc.py)
- Margin % = (net price − cost) ÷ net price
- Floor price = cost ÷ (1 − min margin)
- AMC value = rate per TR × (1 − multi-year discount) × TR × years
- Installation = 8% of equipment list (cost 5.6%); free items keep their cost
- Blended margin = (TCV − total cost) ÷ TCV, required ≥ 22% only when the deal has an AMC or spares contract

## Cipla demo (C001)
Ask: 4 AHUs + 1 chiller (₹35.8L list), 22% off, Net 90 → BLOCK (line margins 9.3% / 7.1%, Net 90 banned).
Counter: 10% off, free installation, 3-yr Comprehensive AMC on 200 TR, 2-yr spares contract at 8% off,
Net 45 → TCV ₹63,88,800, blended 22.6% → APPROVE. Same with a 5-yr AMC → 21.9% → BLOCK.
