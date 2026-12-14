"""The column catalog: every source column classified once; unclassified means "refuse"."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

import yaml

ROOT = Path(os.environ.get("DEID_HOME", Path(__file__).resolve().parents[2]))

# 45 CFR 164.514(b)(2)(i)(A)-(R)
SAFE_HARBOR_CATEGORIES = (
    "name", "address", "date", "phone", "fax", "email", "ssn", "medical_record_number", "health_plan_beneficiary_number",
    "account_number", "certificate_license_number", "vehicle_identifier", "device_identifier", "url", "ip_address",
    "biometric", "photo", "other_unique_identifier",
)
CLASSES = ("key", "date", "zip", "age", "quasi", "free_text", "clinical")


class CatalogError(ValueError):
    pass


@dataclass(frozen=True)
class Catalog:
    version: str
    tables: dict[str, dict[str, str]]

    @classmethod
    def load(cls, path: Path | None = None) -> Catalog:
        d = yaml.safe_load((path or ROOT / "catalog" / "columns.yaml").read_text())
        tables = {t: {c: str(k) for c, k in cols.items()} for t, cols in d["tables"].items()}
        for t, cols in tables.items():
            for c, k in cols.items():
                if k.startswith("direct:"):
                    if k.split(":", 1)[1] not in SAFE_HARBOR_CATEGORIES:
                        raise CatalogError(f"{t}.{c}: {k} is not a Safe Harbor category")
                elif k not in CLASSES:
                    raise CatalogError(f"{t}.{c}: unknown class {k!r}")
        return cls(str(d["version"]), tables)

    def klass(self, table: str, column: str) -> str:
        try:
            return self.tables[table][column]
        except KeyError:
            raise CatalogError(f"{table}.{column} is not classified: refusing (classify it in catalog/columns.yaml)") from None

    def unclassified(self, table: str, columns: list[str]) -> list[str]:
        known = self.tables.get(table, {})
        return [c for c in columns if c not in known]
