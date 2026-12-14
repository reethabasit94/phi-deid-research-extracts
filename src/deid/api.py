"""Release desk API (port 8670): what is approved, what was released, and whether the log is intact.

* ``GET /studies``                        specs on file with validation status today
* ``POST /studies/{study_id}/preview``    cohort size and the k-anonymity outcome, without writing anything
* ``GET /releases``                       manifests of releases on disk
* ``GET /releases/{release_id}``          one manifest, with its signature verified
* ``GET /audit/verify``                   hash-chain check of the audit log
"""

from __future__ import annotations

import json
import os
import re
from datetime import date
from pathlib import Path

import duckdb
from fastapi import FastAPI, HTTPException

from . import audit
from .catalog import ROOT, Catalog
from .extract import cohort
from .kanon import NotAnonymisable, search
from .keys import KeyRing
from .spec import StudySpec, validate
from .transforms import restricted_zip3, zip3

DB = os.environ.get("DEID_DB", "data/warehouse.duckdb")
RELEASES = Path(os.environ.get("DEID_RELEASES", "releases"))
STUDIES = Path(os.environ.get("DEID_STUDIES", ROOT / "studies"))
app = FastAPI(title="phi-deid-research-extracts", version="0.1.0")


def _specs() -> dict[str, StudySpec]:
    out = {}
    for p in sorted(STUDIES.glob("*.yaml")):
        s = StudySpec.load(p)
        out[s.study_id] = s
    return out


@app.get("/healthz")
def healthz() -> dict:
    return {"status": "ok"}


@app.get("/studies")
def studies() -> dict:
    cat, today = Catalog.load(), date.today()
    return {"studies": [{"study_id": s.study_id, "method": s.method, "irb_expires": str(s.irb_expires), "recipient": s.recipient,
                         "problems": validate(s, cat, today)} for s in _specs().values()]}


@app.post("/studies/{study_id}/preview")
def preview(study_id: str) -> dict:
    spec = _specs().get(study_id)
    if spec is None:
        raise HTTPException(404, "no such study spec")
    with duckdb.connect(DB, read_only=True) as con:
        pts = cohort(con, spec, date.today())
    restricted = restricted_zip3()
    lds = spec.method == "limited_data_set"
    recs = [{"id": r.patient_key, "age": r.age, "sex": r.sex, "race": r.race,
             "zip3": re.sub(r"\D", "", str(r.zip))[:5] if lds else zip3(r.zip, restricted),
             "icd10_family": str(r.first_icd10)[:3], "icd10": str(r.first_icd10)} for r in pts.itertuples()]
    p = spec.privacy
    try:
        res = search(recs, p.quasi_identifiers, p.k, p.l, p.sensitive, p.max_suppression)
    except NotAnonymisable as exc:
        return {"study_id": study_id, "eligible": len(recs), "releasable": False, "reason": str(exc)}
    return {"study_id": study_id, "eligible": len(recs), "releasable": True, "suppressed": len(res.suppressed),
            "generalisation": res.levels, "k_achieved": res.k_achieved, "l_achieved": res.l_achieved, "information_loss": res.loss}


@app.get("/releases")
def releases() -> dict:
    out = []
    for m in sorted(RELEASES.glob("*/manifest.json")):
        d = json.loads(m.read_text())
        out.append({k: d[k] for k in ("release_id", "study_id", "method", "created_at", "created_by")} | {"released": d["cohort"]["released"]})
    return {"releases": out}


@app.get("/releases/{release_id}")
def release(release_id: str) -> dict:
    path = RELEASES / release_id / "manifest.json"
    if "/" in release_id or not path.exists():
        raise HTTPException(404, "no such release")
    d = json.loads(path.read_text())
    sig, audit_hash = d.pop("signature"), d.pop("audit_hash", None)
    try:
        ok = KeyRing.from_env().sign(json.dumps(d, sort_keys=True).encode(), sig["key_version"]) == sig["value"]
    except (RuntimeError, KeyError):
        ok = None
    return {**d, "audit_hash": audit_hash, "signature_valid": ok}


@app.get("/audit/verify")
def verify() -> dict:
    with duckdb.connect(DB, read_only=True) as con:
        ok, bad = audit.verify(con)
    return {"intact": ok, "first_broken_seq": bad}
