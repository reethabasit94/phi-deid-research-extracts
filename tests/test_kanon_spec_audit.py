import dataclasses
import random
from datetime import date

import duckdb
import pytest

from deid import audit
from deid.catalog import Catalog, CatalogError
from deid.kanon import NotAnonymisable, generalise, search
from deid.spec import StudySpec, validate


def _people(n: int, seed: int = 1) -> list[dict]:
    rng = random.Random(seed)
    return [{"id": i, "age": rng.randint(20, 95), "sex": rng.choice("FM"), "zip3": rng.choice(["305", "300", "301"]),
             "race": rng.choice(["a", "b", "c"]), "dx": rng.choice(["E11", "I10", "N18"])} for i in range(n)]


def test_search_meets_k_and_l_on_what_it_keeps():
    recs = _people(800)
    res = search(recs, ("age", "sex", "zip3", "race"), k=11, l=2, sensitive="dx", max_suppression=0.05)
    kept = [r for r in recs if r["id"] not in res.suppressed]
    keys = generalise(kept, res.levels)
    sizes: dict = {}
    sens: dict = {}
    for key, r in zip(keys, kept, strict=True):
        sizes[key] = sizes.get(key, 0) + 1
        sens.setdefault(key, set()).add(r["dx"])
    assert min(sizes.values()) >= 11 and res.k_achieved >= 11
    assert min(len(v) for v in sens.values()) >= 2
    assert len(res.suppressed) <= 0.05 * len(recs)
    assert res.nodes_checked == 64


def test_search_prefers_less_generalisation():
    recs = [{"id": i, "age": 40, "sex": "F", "zip3": "305"} for i in range(30)]
    assert search(recs, ("age", "sex", "zip3"), k=5).levels == {"age": 0, "sex": 0, "zip3": 0}


def test_ages_over_89_always_collapse():
    assert generalise([{"age": 93}], {"age": 0}) == [("90+",)]


def test_search_refuses_when_k_unreachable():
    with pytest.raises(NotAnonymisable):
        search(_people(8), ("age",), k=11, max_suppression=0.0)


def test_example_specs_validate(catalog: Catalog, studies):
    for name in ("IRB-2025-0142.yaml", "ED-2025-0007.yaml"):
        assert validate(StudySpec.load(studies / name), catalog, date(2026, 12, 1)) == []


def test_spec_validation_refuses_what_the_method_does_not_allow(catalog: Catalog, studies):
    spec = StudySpec.load(studies / "IRB-2025-0142.yaml")
    bad = dataclasses.replace(spec, release={**spec.release, "patients": [*spec.release["patients"], "mrn", "new_col"],
                                             "notes": ["patient_key", "text"]})
    errs = validate(bad, catalog, date(2028, 1, 1))
    assert any("expired" in e for e in errs)
    assert any("patients.mrn is a direct identifier" in e for e in errs)
    assert any("patients.new_col is not classified" in e for e in errs)
    assert any("notes.text is free text" in e for e in errs)
    ed = StudySpec.load(studies / "ED-2025-0007.yaml")
    assert any("expert_determination needs" in e for e in validate(dataclasses.replace(ed, determination_ref=None), catalog, date(2026, 1, 1)))


def test_catalog_fails_closed(catalog: Catalog, tmp_path):
    with pytest.raises(CatalogError):
        catalog.klass("patients", "favourite_colour")
    p = tmp_path / "c.yaml"
    p.write_text('version: "x"\ntables:\n  t:\n    c: direct:shoe_size\n')
    with pytest.raises(CatalogError, match="not a Safe Harbor category"):
        Catalog.load(p)


def test_audit_chain_detects_edits_and_deletes():
    con = duckdb.connect()
    for i in range(4):
        audit.append(con, "alice", "release_created", "S1", {"n": i})
    assert audit.verify(con) == (True, None)
    con.execute("UPDATE audit_log SET detail = '{\"n\": 99}' WHERE seq = 2")
    assert audit.verify(con) == (False, 2)
    con2 = duckdb.connect()
    for i in range(3):
        audit.append(con2, "bob", "x", None, {"i": i})
    con2.execute("DELETE FROM audit_log WHERE seq = 2")
    assert audit.verify(con2) == (False, 3)
