---
name: missing-docs
purpose: Flag applications that lack required supporting documents.
---
# Missing documents

## Inputs
- The names (file stems) of the documents provided with the application.
- Required set: `payslip`, `employment_letter`, `bank_statement`.

## Steps
1. List which required documents are absent from the provided documents.
2. For each absent document, raise a `MISSING_DOC` flag naming it.
3. Cite a document that does exist (prefer `payslip`, otherwise any provided document), since the missing document itself cannot be cited.
4. If nothing is missing, return an empty list.

## Output
A JSON list of RiskFlag objects with fields `code`, `message`, `cites`.
Example:
```json
[{"code": "MISSING_DOC", "message": "Required document bank_statement not provided.", "cites": ["payslip"]}]
```
