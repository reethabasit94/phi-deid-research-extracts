"""deid CLI: sample | validate | extract | verify-audit | governance-sql | serve."""

from __future__ import annotations

import argparse
import getpass
import json
import os
import sys
from datetime import date
from pathlib import Path


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(prog="deid")
    p.add_argument("--db", default=os.environ.get("DEID_DB", "data/warehouse.duckdb"))
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("sample", help="write a small synthetic clinical warehouse to --db")
    v = sub.add_parser("validate", help="check a study spec against the catalog and its method")
    v.add_argument("spec", type=Path)
    e = sub.add_parser("extract", help="build a release (needs DEID_KEYS)")
    e.add_argument("spec", type=Path)
    e.add_argument("--out", type=Path, default=Path(os.environ.get("DEID_RELEASES", "releases")))
    sub.add_parser("verify-audit")
    g = sub.add_parser("governance-sql", help="Snowflake tags, masking and row access policies from the catalog")
    g.add_argument("--database", default="CLINICAL")
    sv = sub.add_parser("serve")
    sv.add_argument("--port", type=int, default=8670)
    a = p.parse_args(argv)

    from .catalog import Catalog

    if a.cmd == "sample":
        import duckdb

        from .sample import build

        Path(a.db).parent.mkdir(parents=True, exist_ok=True)
        build(duckdb.connect(a.db))
        print(json.dumps({"db": a.db}))
    elif a.cmd == "validate":
        from .spec import StudySpec, validate

        problems = validate(StudySpec.load(a.spec), Catalog.load(), date.today())
        print(json.dumps({"ok": not problems, "problems": problems}, indent=2))
        sys.exit(1 if problems else 0)
    elif a.cmd == "extract":
        import duckdb

        from .extract import Refused, extract
        from .keys import KeyRing
        from .spec import StudySpec

        a.out.mkdir(parents=True, exist_ok=True)
        try:
            r = extract(duckdb.connect(a.db), StudySpec.load(a.spec), Catalog.load(), KeyRing.from_env(), a.out, actor=getpass.getuser())
        except Refused as exc:
            print(json.dumps({"refused": exc.reasons}, indent=2))
            sys.exit(2)
        print(json.dumps({"release_id": r.release_id, "path": str(r.out_dir), "cohort": r.manifest["cohort"],
                          "privacy": r.manifest["privacy"]}, indent=2))
    elif a.cmd == "verify-audit":
        import duckdb

        from .audit import verify

        ok, bad = verify(duckdb.connect(a.db))
        print(json.dumps({"intact": ok, "first_broken_seq": bad}))
        sys.exit(0 if ok else 3)
    elif a.cmd == "governance-sql":
        from .governance import sql

        print(sql(Catalog.load(), database=a.database))
    else:
        import uvicorn

        uvicorn.run("deid.api:app", host="0.0.0.0", port=a.port)


if __name__ == "__main__":
    main()
