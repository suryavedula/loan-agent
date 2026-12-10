---
name: affordability-check
purpose: Flag applications whose existing monthly debt is too high relative to monthly income.
---
# Affordability check

## Inputs
- `monthly_income_chf` and `monthly_debt_chf` from the application.
- Document `payslip` (and `bank_statement` if present) to confirm the income figure.

## Steps
1. Compute the debt-to-income ratio: `monthly_debt_chf / monthly_income_chf`.
2. If the ratio is greater than 0.40, raise a `DTI_HIGH` flag stating the ratio.
3. Cite the documents that evidence income, at minimum `payslip`.
4. If the ratio is 0.40 or lower, return an empty list.

## Output
A JSON list of RiskFlag objects with fields `code`, `message`, `cites`.
Example:
```json
[{"code": "DTI_HIGH", "message": "Debt/income is 0.52, above 0.40.", "cites": ["payslip"]}]
```
