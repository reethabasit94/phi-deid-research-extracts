"""k-anonymity and l-diversity by full-domain generalisation plus bounded suppression.

Each quasi-identifier has a generalisation hierarchy (level 0 = as released). The search visits every
combination of levels (the lattice is small: 4 x 4 x 2 x 2 = 64 nodes) and keeps the one with the least
information loss for which:

* every equivalence class (patients sharing all generalised QI values) has >= k members, after
* suppressing the patients in classes that do not, as long as they are <= ``max_suppression`` of the
  cohort, and
* every remaining class has >= l distinct values of the sensitive attribute (l-diversity), so a class
  of 11 people who all have the same diagnosis does not disclose it.

Information loss is the mean normalised level, plus the suppressed share: suppressing 2% of patients
is often better than coarsening everyone's age to 10-year bands, and the metric lets the search say so.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from itertools import product

Record = dict[str, object]


def _age(level: int) -> Callable[[object], object]:
    def g(a: object) -> object:
        if a is None:
            return None
        a = int(a)
        if a >= 90:
            return "90+"
        if level == 0:
            return a
        if level == 3:
            return "*"
        width = 5 if level == 1 else 10
        lo = a // width * width
        return f"{lo}-{lo + width - 1}"
    return g


def _zip(level: int) -> Callable[[object], object]:
    def g(z: object) -> object:
        if z is None:
            return None
        s = str(z)
        return {0: s, 1: s[:3] if len(s) >= 3 else s, 2: s[:1] + "**", 3: "*"}[level]
    return g


def _flat(level: int) -> Callable[[object], object]:
    return lambda v: v if level == 0 else "*"


HIERARCHY: dict[str, tuple[int, Callable[[int], Callable[[object], object]]]] = {
    "age": (4, _age),        # exact, 5-year, 10-year, suppressed (90+ always collapsed)
    "zip3": (4, _zip),       # as given (zip3, or zip5 for limited data sets), zip3, first digit, suppressed
    "sex": (2, _flat),
    "race": (2, _flat),
}


@dataclass(frozen=True)
class Result:
    levels: dict[str, int]
    k_achieved: int
    l_achieved: int
    suppressed: frozenset[object]
    classes: int
    loss: float
    nodes_checked: int


class NotAnonymisable(RuntimeError):
    pass


def generalise(records: list[Record], levels: dict[str, int]) -> list[tuple]:
    fns = {q: HIERARCHY[q][1](lv) for q, lv in levels.items()}
    return [tuple(fns[q](r.get(q)) for q in levels) for r in records]


def search(records: list[Record], qis: tuple[str, ...], k: int, l: int = 1, sensitive: str | None = None,  # noqa: E741
           max_suppression: float = 0.02, id_field: str = "id") -> Result:
    if not records:
        return Result({q: 0 for q in qis}, 0, 0, frozenset(), 0, 0.0, 0)
    n = len(records)
    best: Result | None = None
    nodes = 0
    for combo in product(*(range(HIERARCHY[q][0]) for q in qis)):
        nodes += 1
        levels = dict(zip(qis, combo, strict=True))
        keys = generalise(records, levels)
        sizes = Counter(keys)
        sens: dict[tuple, set] = {}
        if sensitive and l > 1:
            for key, r in zip(keys, records, strict=True):
                sens.setdefault(key, set()).add(r.get(sensitive))
        bad = {key for key, c in sizes.items() if c < k or (sensitive and l > 1 and len(sens[key]) < l)}
        suppressed = frozenset(r[id_field] for key, r in zip(keys, records, strict=True) if key in bad)
        if len(suppressed) > max_suppression * n:
            continue
        kept = [c for key, c in sizes.items() if key not in bad]
        if not kept:
            continue
        loss = sum(lv / (HIERARCHY[q][0] - 1) for q, lv in levels.items()) / len(levels) + len(suppressed) / n
        l_ach = min((len(sens[key]) for key in sizes if key not in bad), default=0) if sens else 1
        cand = Result(levels, min(kept), l_ach, suppressed, len(kept), round(loss, 6), nodes)
        if best is None or cand.loss < best.loss:
            best = cand
    if best is None:
        raise NotAnonymisable(f"no generalisation reaches k={k}, l={l} with <= {max_suppression:.0%} suppressed (cohort {n})")
    return Result(best.levels, best.k_achieved, best.l_achieved, best.suppressed, best.classes, best.loss, nodes)
