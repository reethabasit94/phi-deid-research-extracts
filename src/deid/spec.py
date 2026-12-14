"""Study release specs: what an IRB approved, validated against the catalog and the de-identification method.

| method                | direct identifiers | dates                         | geography          | free text            |
|-----------------------|--------------------|-------------------------------|--------------------|----------------------|
| safe_harbor           | never              | year only; age >= 90 -> "90+" | ZIP3, restricted->000 | never             |
| expert_determination  | never              | shifted per patient (± days)  | ZIP3, restricted->000 | scrubbed + shifted |
| limited_data_set      | never              | as recorded                   | city/state/ZIP5 allowed | never           |

Expert Determination and Limited Data Sets need paperwork the code cannot produce (a statistician's
determination; a data use agreement); the spec must reference it or the release is refused.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

import yaml

from .catalog import Catalog

METHODS = ("safe_harbor", "expert_determination", "limited_data_set")
QI = ("age", "sex", "zip3", "race")


@dataclass(frozen=True)
class Privacy:
    quasi_identifiers: tuple[str, ...] = ("age", "sex", "zip3")
    k: int = 11
    l: int = 1  # noqa: E741 - l-diversity is called l
    sensitive: str | None = None
    max_suppression: float = 0.02


@dataclass(frozen=True)
class StudySpec:
    study_id: str
    title: str
    irb_protocol: str
    irb_expires: date
    recipient: str
    method: str
    cohort: dict
    release: dict[str, list[str]]
    privacy: Privacy
    max_shift_days: int = 0
    determination_ref: str | None = None
    dua_ref: str | None = None
    raw_sha256: str = field(default="", compare=False)

    @classmethod
    def load(cls, path: Path) -> StudySpec:
        raw = path.read_bytes()
        d = yaml.safe_load(raw)
        ed = d.get("expert_determination") or {}
        p = d.get("privacy") or {}
        return cls(study_id=d["study_id"], title=d.get("title", ""), irb_protocol=str(d["irb_protocol"]),
                   irb_expires=_date(d["irb_expires"]), recipient=d["recipient"], method=d["method"], cohort=d.get("cohort") or {},
                   release={t: list(cols) for t, cols in (d.get("release") or {}).items()},
                   privacy=Privacy(tuple(p.get("quasi_identifiers", ("age", "sex", "zip3"))), int(p.get("k", 11)), int(p.get("l", 1)),
                                   p.get("sensitive"), float(p.get("max_suppression", 0.02))),
                   max_shift_days=int(ed.get("max_shift_days", 0)), determination_ref=ed.get("reference"),
                   dua_ref=(d.get("limited_data_set") or {}).get("data_use_agreement"), raw_sha256=hashlib.sha256(raw).hexdigest())


def _date(x: object) -> date:
    return x if isinstance(x, date) else date.fromisoformat(str(x))


def validate(spec: StudySpec, catalog: Catalog, today: date) -> list[str]:
    """Every reason this spec cannot be released today; empty means go."""
    errs: list[str] = []
    if spec.method not in METHODS:
        errs.append(f"unknown method {spec.method!r}")
    if spec.irb_expires < today:
        errs.append(f"IRB approval {spec.irb_protocol} expired on {spec.irb_expires}")
    if spec.method == "expert_determination" and (not spec.determination_ref or spec.max_shift_days < 1):
        errs.append("expert_determination needs expert_determination.reference and max_shift_days >= 1")
    if spec.method == "limited_data_set" and not spec.dua_ref:
        errs.append("limited_data_set needs limited_data_set.data_use_agreement")
    if spec.privacy.k < 2:
        errs.append("k must be at least 2")
    bad_qi = set(spec.privacy.quasi_identifiers) - set(QI)
    if bad_qi:
        errs.append(f"unknown quasi-identifiers {sorted(bad_qi)}; supported: {QI}")
    if spec.privacy.l > 1 and not spec.privacy.sensitive:
        errs.append("l-diversity needs privacy.sensitive")
    for table, cols in spec.release.items():
        if table not in catalog.tables:
            errs.append(f"table {table} is not in the catalog")
            continue
        for c in catalog.unclassified(table, cols):
            errs.append(f"{table}.{c} is not classified: refused")
        for c in cols:
            k = catalog.tables[table].get(c)
            if k is None:
                continue
            if k.startswith("direct:"):
                errs.append(f"{table}.{c} is a direct identifier ({k.split(':')[1]}): never released under any method")
            elif k == "free_text" and spec.method != "expert_determination":
                errs.append(f"{table}.{c} is free text: only releasable under expert_determination (scrubbed)")
    return errs
