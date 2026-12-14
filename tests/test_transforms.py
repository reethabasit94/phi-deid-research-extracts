from datetime import date

from deid.keys import KeyRing
from deid.transforms import age_on, restricted_zip3, safe_harbor_date, scrub, shift, zip3


def test_zip3_restricted_areas_become_000():
    r = restricted_zip3()
    assert zip3("03601", r) == "000"
    assert zip3("05901-1234", r) == "000"
    assert zip3("30518", r) == "305"
    assert zip3("12", r) is None and zip3(None, r) is None


def test_safe_harbor_dates_keep_only_the_year_and_hide_90_plus_birth_years():
    assert safe_harbor_date("2023-07-14", False, None) == 2023
    assert safe_harbor_date(date(1931, 2, 3), True, 95) is None
    assert safe_harbor_date(date(1960, 2, 3), True, 66) == 1960


def test_age_on_birthday_boundary():
    assert age_on(date(2000, 6, 15), date(2025, 6, 14)) == 24
    assert age_on(date(2000, 6, 15), date(2025, 6, 15)) == 25


def test_date_shift_is_per_patient_per_study_and_preserves_intervals(keys: KeyRing):
    s1 = keys.date_shift("A", "pk1", 182)
    assert s1 == keys.date_shift("A", "pk1", 182)
    assert s1 != 0 and abs(s1) <= 182
    shifts_a = [keys.date_shift("A", f"pk{i}", 182) for i in range(200)]
    shifts_b = [keys.date_shift("B", f"pk{i}", 182) for i in range(200)]
    assert shifts_a != shifts_b
    assert all(s != 0 for s in shifts_a + shifts_b)
    a, b = date(2024, 1, 1), date(2024, 3, 1)
    assert (shift(b, s1) - shift(a, s1)) == (b - a)


def test_pseudonyms_are_scoped_by_study_kind_and_key_version(keys: KeyRing):
    p = keys.pseudonym("A", "patient", "pk1")
    assert p == keys.pseudonym("A", "patient", "pk1") and p.startswith("P")
    assert p != keys.pseudonym("B", "patient", "pk1")
    assert p != keys.pseudonym("A", "encounter", "pk1")
    assert p != keys.pseudonym("A", "patient", "pk1", version="v1")
    assert "pk1" not in p


def test_keyring_from_env_rejects_short_keys(monkeypatch):
    import base64

    import pytest

    monkeypatch.setenv("DEID_KEYS", "v1:" + base64.b64encode(b"short").decode())
    with pytest.raises(RuntimeError, match="256 bits"):
        KeyRing.from_env()
    monkeypatch.setenv("DEID_KEYS", "v1:" + base64.b64encode(b"x" * 32).decode() + ",v2:" + base64.b64encode(b"y" * 32).decode())
    monkeypatch.delenv("DEID_ACTIVE_KEY", raising=False)
    assert KeyRing.from_env().active == "v2"


def test_scrub_removes_known_and_pattern_identifiers():
    note = ("Elena Dunleavy (MRN M4455667) seen 03/14/2024 by Dr. Whitfield. Pt is a 94 year old. "
            "Call 678-555-1234 or elena.d@example.com. Lives in 30518. Next: April 2, 2024; prior 2023-12-01.")
    r = scrub(note, known={"NAME": ["Elena", "Dunleavy"], "MRN": ["M4455667"]})
    for leaked in ("Elena", "Dunleavy", "M4455667", "Whitfield", "678-555-1234", "example.com", "30518", "2024", "94 year"):
        assert leaked not in r.text, leaked
    assert "90+ years old" in r.text
    assert r.counts["NAME"] >= 2 and r.counts["DATE"] == 3


def test_scrub_shifts_dates_instead_of_removing_them_under_expert_determination():
    r = scrub("Admitted 2024-01-10, discharged 01/15/2024.", shift_days=10)
    assert r.text == "Admitted 2024-01-20, discharged 2024-01-25."


def test_scrub_leaves_invalid_dates_redacted():
    assert scrub("on 2024-02-31", shift_days=3).text == "on [DATE]"
