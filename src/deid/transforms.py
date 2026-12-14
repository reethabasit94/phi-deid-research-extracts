"""Column transforms per method, and free-text scrubbing.

Safe Harbor specifics (45 CFR 164.514(b)(2)(i)):
* (B) geographic units smaller than a state: the first three ZIP digits may stay only if the area
  they cover has more than 20,000 people; otherwise they become ``000``
  (``reference/restricted_zip3.csv``, HHS guidance; refresh it with each census);
* (C) all elements of dates except the year; ages over 89 and any date element indicating such an age
  are aggregated into a single category of 90 or older.
"""

from __future__ import annotations

import csv
import re
from collections import Counter
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path

from .catalog import ROOT


def restricted_zip3(path: Path | None = None) -> frozenset[str]:
    with (path or ROOT / "reference" / "restricted_zip3.csv").open() as f:
        return frozenset(r["zip3"].strip().zfill(3) for r in csv.DictReader(f) if r["zip3"].strip())


def zip3(z: object, restricted: frozenset[str]) -> str | None:
    if z is None:
        return None
    digits = re.sub(r"\D", "", str(z))
    if len(digits) < 3:
        return None
    z3 = digits[:3]
    return "000" if z3 in restricted else z3


def age_on(birth: date | None, on: date) -> int | None:
    if birth is None:
        return None
    return on.year - birth.year - ((on.month, on.day) < (birth.month, birth.day))


def to_date(x: object) -> date | None:
    if x is None or x == "":
        return None
    if isinstance(x, datetime):
        return x.date()
    if isinstance(x, date):
        return x
    return date.fromisoformat(str(x)[:10])


def safe_harbor_date(d: object, is_birth: bool, age: int | None) -> int | None:
    """Year only; for a birth date of someone 90+, nothing (the year would reveal the age)."""
    dd = to_date(d)
    if dd is None:
        return None
    if is_birth and age is not None and age >= 90:
        return None
    return dd.year


def shift(d: object, days: int) -> date | None:
    dd = to_date(d)
    return dd + timedelta(days=days) if dd else None


# -- free text ------------------------------------------------------------------------------------
_MONTHS = "jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec|january|february|march|april|june|july|august|september|october|november|december"
PATTERNS: dict[str, re.Pattern[str]] = {
    "SSN": re.compile(r"\b\d{3}-\d{2}-\d{4}\b"),
    "EMAIL": re.compile(r"\b[\w.+-]+@[\w-]+\.[\w.-]+\b"),
    "URL": re.compile(r"\bhttps?://\S+|\bwww\.\S+", re.I),
    "IP": re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b"),
    "PHONE": re.compile(r"(?<!\d)(?:\+?1[-.\s]?)?\(?\d{3}\)?[-.\s]?\d{3}[-.\s]?\d{4}(?!\d)"),
    "MRN": re.compile(r"\b(?:MRN|med(?:ical)?\s*rec(?:ord)?\s*(?:no|number|#)?)[:#\s]*[A-Z]{0,3}\d{5,}\b", re.I),
    "ZIP": re.compile(r"\b\d{5}(?:-\d{4})?\b"),
    "DOCTOR": re.compile(r"\b(?:Dr|Doctor)\.?\s+[A-Z][a-z]+(?:\s+[A-Z][a-z]+)?"),
}
DATE_PATTERNS = (
    (re.compile(r"\b(\d{4})-(\d{1,2})-(\d{1,2})\b"), "ymd"),
    (re.compile(r"\b(\d{1,2})/(\d{1,2})/(\d{4})\b"), "mdy"),
    (re.compile(rf"\b({_MONTHS})\.?\s+(\d{{1,2}}),?\s+(\d{{4}})\b", re.I), "month_name"),
)
AGE_90 = re.compile(r"\b(9\d|1[0-1]\d)\s*(?:-\s*)?(?:years?[- ]old|y/?o|yrs?)\b", re.I)


@dataclass
class ScrubResult:
    text: str
    counts: Counter[str] = field(default_factory=Counter)


def scrub(text: str | None, *, known: dict[str, list[str]] | None = None, shift_days: int | None = None) -> ScrubResult:
    """Remove identifiers from narrative text.

    ``known``: this patient's own identifiers from structured data (names, MRN, phone...), replaced
    wherever they appear, including inside words the patterns would miss. ``shift_days``: shift dates
    (expert determination) instead of removing them, so intervals in the note stay true.
    Rule-based scrubbing has residual risk: it is a control, and releases with text need the expert's
    sign-off on exactly this scrubber's version.
    """
    if not text:
        return ScrubResult(text or "")
    counts: Counter[str] = Counter()
    out = text
    for label, values in (known or {}).items():
        for v in sorted({v for v in values if v and len(str(v)) >= 2}, key=len, reverse=True):
            out, n = re.subn(rf"(?<!\w){re.escape(str(v))}(?!\w)", f"[{label}]", out, flags=re.I)
            counts[label] += n
    for pattern, kind in DATE_PATTERNS:
        out, n = pattern.subn(lambda m, kind=kind: _date_sub(m, kind, shift_days), out)
        counts["DATE"] += n
    out, n = AGE_90.subn("90+ years old", out)
    counts["AGE_90"] += n
    for label, pattern in PATTERNS.items():
        out, n = pattern.subn(f"[{label}]", out)
        counts[label] += n
    return ScrubResult(out, Counter({k: v for k, v in counts.items() if v}))


def _date_sub(m: re.Match[str], kind: str, shift_days: int | None) -> str:
    if shift_days is None:
        return "[DATE]"
    try:
        if kind == "ymd":
            d = date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        elif kind == "mdy":
            d = date(int(m.group(3)), int(m.group(1)), int(m.group(2)))
        else:
            d = datetime.strptime(f"{m.group(1)[:3]} {m.group(2)} {m.group(3)}", "%b %d %Y").date()
    except ValueError:
        return "[DATE]"
    return (d + timedelta(days=shift_days)).isoformat()
