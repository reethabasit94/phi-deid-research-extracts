# 0002: Pseudonyms and date shifts are keyed per study

Status: accepted

## Context

Researchers need stable identifiers to join a release's tables, and Expert Determination releases need real intervals (admission to first HbA1c, length of stay). There are two risks:
- **Cross-study joins:** two studies that receive the same patient id can be joined into one richer, more identifiable record.
- **Derived codes:** a re-identification code derived from the person (a hash of the MRN) is reversible by anyone who can enumerate MRNs. 45 CFR 164.514(c) rules this out.

## Decision

- **Pseudonym:** `HMAC-SHA256(key, "study|kind|internal_key")`, truncated to 80 bits and base32 encoded, with a kind prefix (`P…`, `E…`). The internal key is a surrogate, not an MRN, and the HMAC key lives in the secret store.
- **Date shift:** `HMAC(key, "shift|study|patient")` mapped to `[-max, -1] ∪ [1, max]` days.
  - Zero is excluded, so no patient's dates come out unshifted.
  - The same offset applies to every date column and to dates found in that patient's notes.
- **Keys are versioned.** The manifest records the version used, and rotation adds a version without changing the active key of a running study.

## Consequences

- Within a study, ids are stable across refreshes as long as the key version is unchanged. Across studies they are unlinkable.
- Re-identification for a safety signal, which the IRB permits, needs the key. Only the honest broker role holds it.
- Shifting dates inside free text preserves intervals but not weekdays or seasons. Studies that need seasonality must ask for Safe Harbor years or a Limited Data Set.
