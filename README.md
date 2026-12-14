# phi-deid-research-extracts

Builds de-identified research extracts from a clinical warehouse. Each extract follows the HIPAA method its IRB approved, and every decision is recorded so a reviewer can trace it.

A researcher's request becomes a **study spec**: a YAML file stating what the IRB approved. The pipeline then:

1. **Validates the spec against the column catalog.** It refuses unclassified columns, direct identifiers, free text under the wrong method, an expired IRB approval, and missing paperwork.
2. **Selects the cohort.**
3. **Generalises quasi-identifiers until k-anonymity and l-diversity hold.** This uses the smallest generalisation that works, with a bounded suppression budget.
4. **Transforms every column according to its class.**
5. **Runs the release gate.** The gate scans every output cell for identifier patterns and for the cohort's own MRNs, SSNs, phone numbers, e-mails and surnames, and refuses the whole release on a hit.
6. **Writes parquet with a signed manifest.**
7. **Records the result in a hash-chained audit log.** Refusals are recorded too.

The same catalog also generates the Snowflake tags, masking policies and row access policy. A column classified once is protected both in extracts and in the warehouse.

```
studies/*.yaml ──► validate ──► cohort ──► k-anon / l-div ──► transform ──► release gate ──► parquet + signed manifest
      ▲                │                                                        │                     │
catalog/columns.yaml ──┴──────────── governance-sql ──► Snowflake tags + masking + row access          └──► audit_log (hash chain)
```

## Methods

| method | identifiers | dates | geography | free text | paperwork |
|---|---|---|---|---|---|
| `safe_harbor` | never | year only; birth year withheld at 90+ | ZIP3; restricted ZIP3 → `000` | refused | none |
| `expert_determination` | never | shifted per patient, ±N days | ZIP3; restricted → `000` | scrubbed; dates shifted | determination reference |
| `limited_data_set` | never | as recorded | ZIP5 | refused | data use agreement |

These rules come from the following parts of the regulation:
- **Safe Harbor** follows 45 CFR 164.514(b)(2).
  - The 18 identifier categories are the only `direct:*` classes the catalog accepts.
  - ZIP3s whose area has 20,000 people or fewer are listed in `reference/restricted_zip3.csv`.
- **Expert Determination** follows 164.514(b)(1).
  - The statistician's determination covers this scrubber and these transforms.
  - So the spec must reference it.
- **Limited Data Sets** follow 164.514(e).

## Column classes

`catalog/columns.yaml` classifies every source column exactly once:
- `key` is released only as a study-scoped HMAC pseudonym.
- `direct:<category>` is never released.
- `date`, `zip` and `quasi` are transformed by method and by the k-anonymity result.
- `free_text` is released only when scrubbed, and only under `expert_determination`.
- `clinical` is released as is.

A source table that gains a column refuses every release from that table until someone classifies it. See [ADR 0001](docs/adr/0001-fail-closed-column-catalog.md).

## Pseudonyms and date shifts

Both come from versioned secret keys: `DEID_KEYS="v1:<base64>,v2:<base64>"` and `DEID_ACTIVE_KEY`.

**Pseudonyms** are HMAC over `study|kind|internal key`:
- Two studies' extracts cannot be joined on patient.
- An encounter pseudonym never collides with a patient pseudonym.
- Nothing is derived from the person.

**Date shifts** are per patient and per study, and never zero. Intervals within a patient survive in every table and in note text.

See [ADR 0002](docs/adr/0002-study-scoped-pseudonyms-and-date-shifts.md).

## k-anonymity and l-diversity

The quasi-identifiers (age, sex, ZIP3, race) are generalised over a 64-node lattice:
- **age:** exact, 5-year, 10-year, or suppressed;
- **ZIP:** as given, ZIP3, first digit, or suppressed;
- **sex and race:** kept or suppressed.

The search keeps the node with the least information loss for which:
- every equivalence class has at least k patients, after suppressing at most `max_suppression` of the cohort;
- every class has at least l distinct values of the sensitive attribute.

If no node qualifies, the release is refused with that reason. The manifest records the generalisation, the k and l achieved, the number of equivalence classes and the suppression count. See [ADR 0003](docs/adr/0003-release-gate-refuses-not-repairs.md).

## Run it

```bash
uv venv && uv pip install -e ".[dev]"
deid sample                                     # synthetic warehouse with PHI in every hiding place → data/warehouse.duckdb
deid validate studies/IRB-2025-0142.yaml
export DEID_KEYS="v1:$(head -c 32 /dev/urandom | base64)"
deid extract studies/IRB-2025-0142.yaml         # → releases/<release_id>/{*.parquet, manifest.json}
deid extract studies/ED-2025-0007.yaml          # notes scrubbed, dates shifted
deid verify-audit
deid governance-sql > governance.sql            # tags + masking + row access for Snowflake
deid serve                                      # API on :8670
pytest -q
```

`deid extract` exits with code 2 and lists every reason when it refuses. Refusals are audited too.

## API (port 8670)

| endpoint | purpose |
|---|---|
| `GET /studies` | specs on file and any problems with them today |
| `POST /studies/{id}/preview` | cohort size and k-anonymity outcome; writes nothing |
| `GET /releases`, `GET /releases/{id}` | manifests, with the signature verified |
| `GET /audit/verify` | hash-chain check; returns the first broken sequence number |

## Warehouse governance (Snowflake)

**Terraform** (`governance/terraform`) creates:
- roles: `PHI_ADMIN`, `DEID_ENGINEER`, and one `STUDY_*` role per approved study;
- the warehouse;
- the research schema and its grants.

**`deid governance-sql`** generates, from the catalog:
- a `phi_class` tag on every classified column;
- tag-based masking policies:
  - identifiers become `***` for everyone except `PHI_ADMIN`;
  - dates are truncated to the year for `DEID_ENGINEER`;
  - ZIPs are cut to ZIP3;
- a `study_cohort` row access policy, so a study role sees only its own patients.

**`governance/audit_queries.sql`** reports who read a PHI-tagged column, using `ACCESS_HISTORY`.

**`dags/deid_governance.py`** runs nightly. It verifies the audit chain, re-validates every spec (catching expired IRBs) and re-applies the generated policies.

## Layout

```
src/deid/      catalog, spec, keys, transforms, kanon, extract, audit, governance, api, cli, sample
catalog/       column classification (the one source of truth)
studies/       IRB-approved study specs
reference/     restricted ZIP3 list
governance/    Terraform (roles, warehouse, grants) and access-history queries
dags/          nightly governance DAG
tests/         transforms, scrubber, keys, k-anonymity, specs, audit chain, end-to-end extracts, API
```

## Limits

- **The scrubber is rule based.** It catches the patient's own identifiers from structured data and the common patterns. It will miss an unusual identifier in prose, such as a neighbour's name or a rare occupation. That is why free text is refused under Safe Harbor and needs an expert's sign-off.
- **k-anonymity protects against linkage on the declared quasi-identifiers only.** Choosing them is part of the IRB review, not something the code decides.
- **The restricted ZIP3 list must be refreshed** after each decennial census.
