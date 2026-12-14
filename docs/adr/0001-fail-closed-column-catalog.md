# 0001: The column catalog fails closed

Status: accepted

## Context

Source tables change without notice. EHR upgrades add columns such as `preferred_name`, `emergency_contact_phone` or `gender_identity_note`. A pattern-based approach ("release everything except columns that look like PHI") lets every new column through until someone notices, and only after it has been released.

## Decision

- Every column that can reach an extract is listed once in `catalog/columns.yaml`, with one of these classes: `key`, `direct:<Safe Harbor category>`, `date`, `zip`, `quasi`, `free_text`, `clinical`.
- `direct:` accepts only the 18 categories of 45 CFR 164.514(b)(2). A typo fails at load time, not at release.
- Before a release, the source table is described, and any column missing from the catalog refuses the release from that table. This applies even if the spec does not ask for that column, because its presence means the catalog is stale.
- The same catalog generates the Snowflake `phi_class` tags and masking policies. Classifying a column protects it in both places.

## Consequences

- A schema change blocks releases from the affected table until someone classifies the new column. This is intentional, and it shows up as an audited refusal with the column names.
- Classification is a reviewed change to one file. Its git history shows who decided a column was clinical rather than identifying, and when.
