# 0003: k-anonymity is searched and the release gate refuses rather than repairs

Status: accepted

## Context

Removing identifiers is not enough. Rare combinations of age, sex, ZIP3 and race can single a person out, and a transform bug or a mis-classified column can leak an identifier the transforms were never shown.

## Decision

**k-anonymity and l-diversity.** Every combination of generalisation levels is evaluated (64 nodes). The pipeline keeps the one with the least information loss that satisfies k, l and the suppression budget.
- Loss counts both coarsening and suppression. Dropping 2% of patients can beat coarsening every age to 10-year bands.
- Ages 90 and over always collapse to `90+`.
- If nothing qualifies, the release is refused. The pipeline never quietly lowers k.

**The release gate** runs after the transforms, on the exact frames about to be written. It looks for two things:
- identifier patterns: SSN, phone, e-mail, MRN, and ZIP5 outside a Limited Data Set;
- every MRN, SSN, phone number, e-mail and surname of the released cohort, taken from the source.

A hit refuses the entire release, and nothing reaches the release folder because writes go to a staging directory that is renamed only after signing. The gate does not redact what it finds: a hit means the catalog or a transform is wrong, and patching the output would hide that.

## Consequences

- Some legitimate values may trip the gate; for example, a lab value column is excluded from the ZIP5 check. Exclusions are explicit in code and reviewed.
- Refusals are audited with their reasons, so the hash-chained log shows the attempts as well as the releases.
