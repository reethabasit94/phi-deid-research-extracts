"""Build one research release: validate -> cohort -> k-anonymity -> transform -> release gate -> sign -> audit.

Nothing is written to the release folder until the release gate has scanned every output cell:
direct-identifier patterns (SSN, phone, e-mail, MRN) and the cohort's own identifiers from the source
(their MRNs, SSNs, phone numbers, e-mails, surnames) must not appear anywhere. A hit refuses the whole
release; the gate does not try to fix it, because a hit means a classification or a transform is
wrong and must be fixed in the catalog or the code.
"""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import uuid
from collections import Counter
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path

import duckdb
import pandas as pd

from . import audit
from .catalog import Catalog
from .kanon import HIERARCHY, NotAnonymisable, search
from .keys import KeyRing
from .spec import StudySpec, validate
from .transforms import PATTERNS, age_on, restricted_zip3, safe_harbor_date, scrub, shift, to_date, zip3

GATE_PATTERNS = ("SSN", "EMAIL", "PHONE", "MRN")


class Refused(RuntimeError):
    def __init__(self, reasons: list[str]):
        super().__init__("; ".join(reasons))
        self.reasons = reasons


@dataclass(frozen=True)
class Release:
    release_id: str
    out_dir: Path
    manifest: dict


def _df(con: duckdb.DuckDBPyConnection, sql: str, params: list | None = None) -> pd.DataFrame:
    cur = con.execute(sql, params or [])
    cols = [c[0] for c in cur.description]
    return pd.DataFrame(cur.fetchall(), columns=cols)


def cohort(con: duckdb.DuckDBPyConnection, spec: StudySpec, ref: date) -> pd.DataFrame:
    """Patients meeting the cohort criteria, with the internal fields de-identification needs."""
    c = spec.cohort
    prefixes = [str(p) for p in c.get("diagnosis_prefixes", [])]
    start, end = (to_date(x) for x in c.get("diagnosed_between", [None, None]))
    dx = _df(con, """
        SELECT patient_key, min(diagnosis_date) AS first_dx, arg_min(icd10, diagnosis_date) AS first_icd10
        FROM diagnoses
        WHERE (?::BOOLEAN OR list_has_any([left(icd10, 3)], ?::VARCHAR[]))
          AND (?::DATE IS NULL OR diagnosis_date >= ?::DATE) AND (?::DATE IS NULL OR diagnosis_date <= ?::DATE)
        GROUP BY patient_key""", [not prefixes, prefixes, start, start, end, end])
    pts = _df(con, "SELECT * FROM patients")
    df = pts.merge(dx, on="patient_key", how="inner")
    df["age"] = [age_on(to_date(b), ref) for b in df["birth_date"]]
    if c.get("min_age") is not None:
        df = df[df["age"].notna() & (df["age"] >= int(c["min_age"]))]
    if c.get("max_age") is not None:
        df = df[df["age"] <= int(c["max_age"])]
    return df.reset_index(drop=True)


def extract(con: duckdb.DuckDBPyConnection, spec: StudySpec, catalog: Catalog, keys: KeyRing, out_root: Path, *,
            actor: str, today: date | None = None) -> Release:
    today = today or date.today()
    reasons = validate(spec, catalog, today)
    for table in spec.release:
        if table in catalog.tables:
            source_cols = [r[0] for r in con.execute(f"DESCRIBE {table}").fetchall()]
            new = catalog.unclassified(table, source_cols)
            if new:
                reasons.append(f"{table} has unclassified source columns {new}: classify them before any release from this table")
    if reasons:
        audit.append(con, actor, "release_refused", spec.study_id, {"reasons": reasons, "spec_sha256": spec.raw_sha256})
        raise Refused(reasons)

    restricted = restricted_zip3()
    lds = spec.method == "limited_data_set"
    pts = cohort(con, spec, today)
    records = [{"id": r.patient_key, "age": r.age, "sex": r.sex, "race": r.race,
                "zip3": (re.sub(r"\D", "", str(r.zip))[:5] or None) if lds else zip3(r.zip, restricted),
                "icd10_family": str(r.first_icd10)[:3], "icd10": str(r.first_icd10)} for r in pts.itertuples()]
    p = spec.privacy
    try:
        anon = search(records, p.quasi_identifiers, p.k, p.l, p.sensitive, p.max_suppression)
    except NotAnonymisable as exc:
        audit.append(con, actor, "release_refused", spec.study_id, {"reasons": [str(exc)], "spec_sha256": spec.raw_sha256})
        raise Refused([str(exc)]) from exc
    keep = pts[~pts["patient_key"].isin(anon.suppressed)].reset_index(drop=True)
    level = {q: anon.levels.get(q) for q in ("age", "sex", "race", "zip3")}
    gen = {q: HIERARCHY[q][1](lv) for q, lv in level.items() if lv is not None}
    by_key = {r["id"]: r for r in records}
    offsets = {k: keys.date_shift(spec.study_id, k, spec.max_shift_days) for k in keep["patient_key"]} \
        if spec.method == "expert_determination" else {}
    known = {r.patient_key: {"NAME": [r.first_name, r.last_name], "MRN": [r.mrn], "SSN": [r.ssn], "PHONE": [r.phone],
                             "EMAIL": [r.email], "ADDRESS": [r.street]} for r in keep.itertuples()}

    release_id = f"{spec.study_id}-{datetime.now(UTC):%Y%m%dT%H%M%SZ}-{uuid.uuid4().hex[:4]}"
    staging = out_root / f".{release_id}.staging"
    staging.mkdir(parents=True)
    scrubbed: Counter[str] = Counter()
    rows: dict[str, int] = {}
    frames: dict[str, pd.DataFrame] = {}
    try:
        for table, cols in spec.release.items():
            src = _df(con, f"SELECT {', '.join(dict.fromkeys(['patient_key', *cols]))} FROM {table} "
                           "WHERE patient_key IN (SELECT unnest(?::VARCHAR[]))", [list(map(str, keep["patient_key"]))])
            out = pd.DataFrame(index=src.index)
            for col in cols:
                klass = catalog.klass(table, col)
                out_cols = _transform(table, col, klass, src, spec, keys, level, gen, by_key, offsets, known, restricted, scrubbed)
                for name, series in out_cols.items():
                    out[name] = series
            frames[table] = out
            rows[table] = len(out)
        hits = gate(frames, keep, allow_zip5=lds)
        if hits:
            raise Refused([f"release gate: {h}" for h in hits[:20]])
        files = {}
        writer = duckdb.connect()
        for table, frame in frames.items():
            path = staging / f"{table}.parquet"
            writer.register("frame", frame)
            writer.execute(f"COPY frame TO '{path.as_posix()}' (FORMAT parquet)")
            writer.unregister("frame")
            files[table] = {"rows": rows[table], "sha256": hashlib.sha256(path.read_bytes()).hexdigest(), "columns": list(frame.columns)}
        writer.close()
    except Exception as exc:
        shutil.rmtree(staging, ignore_errors=True)
        detail = exc.reasons if isinstance(exc, Refused) else [f"{type(exc).__name__}: {exc}"]
        audit.append(con, actor, "release_refused", spec.study_id, {"reasons": detail, "spec_sha256": spec.raw_sha256})
        raise

    manifest = {
        "release_id": release_id, "study_id": spec.study_id, "irb_protocol": spec.irb_protocol, "recipient": spec.recipient,
        "method": spec.method, "determination_ref": spec.determination_ref, "dua_ref": spec.dua_ref,
        "spec_sha256": spec.raw_sha256, "catalog_version": catalog.version, "key_version": keys.active,
        "created_at": datetime.now(UTC).isoformat(), "created_by": actor, "age_reference_date": today.isoformat(),
        "cohort": {"eligible": len(pts), "released": len(keep), "suppressed": len(anon.suppressed)},
        "privacy": {"k_required": p.k, "k_achieved": anon.k_achieved, "l_required": p.l, "l_achieved": anon.l_achieved,
                    "generalisation": anon.levels, "equivalence_classes": anon.classes, "information_loss": anon.loss},
        "free_text_redactions": dict(scrubbed), "files": files,
    }
    body = json.dumps(manifest, sort_keys=True).encode()
    manifest["signature"] = {"alg": "HMAC-SHA256", "key_version": keys.active, "value": keys.sign(body)}
    manifest["audit_hash"] = audit.append(con, actor, "release_created", spec.study_id,
                                          {"release_id": release_id, "manifest_sha256": hashlib.sha256(body).hexdigest(),
                                           "rows": rows, "k": anon.k_achieved, "suppressed": len(anon.suppressed)})
    (staging / "manifest.json").write_text(json.dumps(manifest, indent=2))
    final = out_root / release_id
    staging.rename(final)
    return Release(release_id, final, manifest)


def _transform(table: str, col: str, klass: str, src: pd.DataFrame, spec: StudySpec, keys: KeyRing, level: dict, gen: dict,
               by_key: dict, offsets: dict, known: dict, restricted: frozenset[str], scrubbed: Counter) -> dict[str, pd.Series]:
    pk = src["patient_key"]
    s = src[col]
    m = spec.method
    if klass == "key":
        kind = col.removesuffix("_key")
        return {col: s.map(lambda v: keys.pseudonym(spec.study_id, kind, v) if v is not None else None)}
    if klass == "date":
        is_birth = col == "birth_date"
        ages = pk.map(lambda k: by_key[k]["age"])
        if is_birth and level.get("age") not in (None, 0):
            return {"age_group": ages.map(gen["age"])}
        if is_birth and m != "limited_data_set":
            over = ages >= 90
            if m == "safe_harbor":
                return {"birth_year": pd.Series([None if o else safe_harbor_date(v, True, a) for v, a, o in zip(s, ages, over, strict=True)],
                                                index=src.index, dtype="object")}
            return {col: pd.Series([None if o else shift(v, offsets[k]) for v, k, o in zip(s, pk, over, strict=True)], index=src.index)}
        if m == "safe_harbor":
            return {col.removesuffix("_date").removesuffix("_at") + "_year": s.map(lambda v: safe_harbor_date(v, False, None))}
        if m == "expert_determination":
            return {col: pd.Series([shift(v, offsets[k]) for v, k in zip(s, pk, strict=True)], index=src.index)}
        return {col: s}
    if klass == "zip":
        if m == "limited_data_set":
            z = s.map(lambda v: re.sub(r"\D", "", str(v))[:5] if v is not None else None)
            return {"zip": z.map(gen["zip3"]) if "zip3" in gen else z}
        z3 = s.map(lambda v: zip3(v, restricted))
        return {"zip3": z3.map(gen["zip3"]) if "zip3" in gen else z3}
    if klass == "quasi":
        return {col: s.map(gen[col]) if col in gen else s}
    if klass == "free_text":
        out = []
        for v, k in zip(s, pk, strict=True):
            r = scrub(v, known=known.get(k), shift_days=offsets.get(k))
            scrubbed.update(r.counts)
            out.append(r.text)
        return {col: pd.Series(out, index=src.index)}
    if klass == "clinical":
        return {col: s}
    raise Refused([f"{table}.{col}: class {klass} cannot be released"])


def gate(frames: dict[str, pd.DataFrame], cohort_df: pd.DataFrame, allow_zip5: bool = False) -> list[str]:
    """Scan every string cell for identifier patterns and for the cohort's own identifiers."""
    needles = set()
    for col in ("mrn", "ssn", "phone", "email"):
        needles |= {str(v).lower() for v in cohort_df.get(col, []) if v and len(str(v)) >= 6}
    surnames = {str(v).lower() for v in cohort_df.get("last_name", []) if v and len(str(v)) >= 4}
    hits = []
    for table, frame in frames.items():
        for col in frame.columns:
            for i, v in frame[col].items():
                if not isinstance(v, str) or not v:
                    continue
                low = v.lower()
                for label in GATE_PATTERNS:
                    if PATTERNS[label].search(v):
                        hits.append(f"{table}.{col} row {i}: {label} pattern")
                if any(n in low for n in needles):
                    hits.append(f"{table}.{col} row {i}: a cohort identifier value")
                words = set(re.findall(r"[a-z]{4,}", low))
                if words & surnames:
                    hits.append(f"{table}.{col} row {i}: a cohort surname")
                if not allow_zip5 and PATTERNS["ZIP"].search(v) and col not in ("value", "loinc"):
                    hits.append(f"{table}.{col} row {i}: 5-digit ZIP")
    return hits
