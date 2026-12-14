import json
from datetime import date

import duckdb
import pytest
from fastapi.testclient import TestClient

from deid import audit
from deid.extract import Refused, extract, gate
from deid.governance import sql
from deid.spec import StudySpec

TODAY = date(2026, 12, 1)


def _read(path):
    return duckdb.connect().execute(f"SELECT * FROM read_parquet('{path.as_posix()}')").df()


def _identifiers(con):
    rows = con.execute("SELECT mrn, ssn, phone, email, first_name, last_name, street FROM patients").fetchall()
    return {v for r in rows for v in r}


def _all_text(frame):
    return [str(v) for col in frame.columns for v in frame[col] if v is not None]


def test_safe_harbor_release(warehouse, catalog, keys, studies, tmp_path):
    spec = StudySpec.load(studies / "IRB-2025-0142.yaml")
    rel = extract(warehouse, spec, catalog, keys, tmp_path, actor="tester", today=TODAY)
    pts = _read(rel.out_dir / "patients.parquet")
    labs = _read(rel.out_dir / "labs.parquet")
    assert "patient_key" in pts and not pts["patient_key"].str.startswith("pk").any()
    assert "zip" not in pts.columns and set(pts["zip3"].dropna()) <= {"305", "300", "301", "000", "3**", "*"}
    assert "000" in set(pts["zip3"]) or rel.manifest["privacy"]["generalisation"]["zip3"] > 0
    if "birth_year" in pts:
        assert pts["birth_year"].dropna().astype(int).max() <= TODAY.year
    assert "collected_year" in labs.columns and "collected_at" not in labs.columns
    ids = {str(v).lower() for v in _identifiers(warehouse)}
    for frame in (pts, labs, _read(rel.out_dir / "diagnoses.parquet")):
        assert not ids & {s.lower() for s in _all_text(frame)}
    m = json.loads((rel.out_dir / "manifest.json").read_text())
    sig = m.pop("signature")
    m.pop("audit_hash")
    assert keys.sign(json.dumps(m, sort_keys=True).encode(), sig["key_version"]) == sig["value"]
    assert m["privacy"]["k_achieved"] >= 11 and m["cohort"]["released"] == len(pts)
    assert audit.verify(warehouse) == (True, None)
    assert not list(tmp_path.glob(".*.staging"))


def test_expert_determination_release_scrubs_and_shifts_notes(warehouse, catalog, keys, studies, tmp_path):
    spec = StudySpec.load(studies / "ED-2025-0007.yaml")
    rel = extract(warehouse, spec, catalog, keys, tmp_path, actor="tester", today=TODAY)
    notes = _read(rel.out_dir / "notes.parquet")
    encs = _read(rel.out_dir / "encounters.parquet")
    assert len(notes) > 0 and rel.manifest["free_text_redactions"]["NAME"] > 0
    assert not notes["text"].str.contains("Whitfield|MRN M|@example.com", regex=True).any()
    assert not notes["text"].str.contains(r"\b9\d year old", regex=True).any()
    stay = (encs["discharge_date"] - encs["admit_date"]).dt.days
    assert stay.between(0, 6).all()
    src = warehouse.execute("SELECT min(admit_date) FROM encounters").fetchone()[0]
    assert encs["admit_date"].min().date() != src


def test_unclassified_source_column_refuses_and_is_audited(warehouse, catalog, keys, studies, tmp_path):
    warehouse.execute("ALTER TABLE patients ADD COLUMN preferred_name VARCHAR")
    out = tmp_path / "releases"
    out.mkdir()
    with pytest.raises(Refused, match="unclassified source columns"):
        extract(warehouse, StudySpec.load(studies / "IRB-2025-0142.yaml"), catalog, keys, out, actor="t", today=TODAY)
    last = warehouse.execute("SELECT action FROM audit_log ORDER BY seq DESC LIMIT 1").fetchone()[0]
    assert last == "release_refused" and not any(out.iterdir())


def test_gate_catches_leaks():
    import pandas as pd

    cohort = pd.DataFrame({"mrn": ["M1234567"], "last_name": ["Pemberton"], "ssn": [None], "phone": [None], "email": [None]})
    frames = {"t": pd.DataFrame({"a": ["fine", "seen pemberton", "id M1234567", "123-45-6789", "zip 30518"]})}
    hits = gate(frames, cohort)
    assert len(hits) == 4 and not any("row 0" in h for h in hits)


def test_governance_sql_tags_every_non_clinical_column(catalog):
    out = sql(catalog)
    assert "SET TAG GOVERNANCE.phi_class = 'direct__ssn'" in out
    assert "PATIENTS MODIFY COLUMN ZIP SET TAG" in out
    assert "MODIFY COLUMN ICD10" not in out
    assert "IS_ROLE_IN_SESSION('PHI_ADMIN')" in out


def test_api(warehouse, catalog, keys, studies, tmp_path, monkeypatch):
    rel = extract(warehouse, StudySpec.load(studies / "IRB-2025-0142.yaml"), catalog, keys, tmp_path, actor="t", today=TODAY)
    db = warehouse.execute("SELECT path FROM duckdb_databases() WHERE database_name = current_database()").fetchone()[0]
    warehouse.close()
    import deid.api as api

    monkeypatch.setattr(api, "DB", db)
    monkeypatch.setattr(api, "RELEASES", tmp_path)
    monkeypatch.setattr(api, "KeyRing", type("K", (), {"from_env": staticmethod(lambda: keys)}))
    c = TestClient(api.app)
    assert [r["release_id"] for r in c.get("/releases").json()["releases"]] == [rel.release_id]
    assert c.get(f"/releases/{rel.release_id}").json()["signature_valid"] is True
    assert c.get("/audit/verify").json() == {"intact": True, "first_broken_seq": None}
    assert c.get("/releases/nope").status_code == 404
    pv = c.post("/studies/IRB-2025-0142/preview").json()
    assert pv["eligible"] > 0
