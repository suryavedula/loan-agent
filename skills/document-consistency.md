---
name: document-consistency
purpose: Flag applications where the stated income disagrees with the income shown in the supporting documents.
---
# Document consistency

## Inputs
- `monthly_income_chf` stated in the application.
- Documents `payslip` and `employment_letter` (salary figures), plus `bank_statement` if present.

## Steps
1. Read the gross or net monthly salary from the `payslip`; compare with the stated income (use the same basis the applicant stated).
2. Cross-check against the salary in `employment_letter`.
3. If any document differs from the stated income by more than 10%, raise an `INCOME_MISMATCH` flag naming both figures.
4. Cite every document whose figure disagrees, plus the document it was compared against. Cite only documents that exist.
5. If all figures agree within 10%, return an empty list.

## Output
A JSON list of RiskFlag objects with fields `code`, `message`, `cites`.
Example:
```json
[{"code": "INCOME_MISMATCH", "message": "Stated CHF 9,000 vs payslip CHF 6,500.", "cites": ["payslip", "employment_letter"]}]
```
