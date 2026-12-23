"""Run every report of a directory on its datasource: the CI check of ``examples/ci``.

    python check_reports.py reports/ [--datasources FILE] [-p [REPORT_ID:]NAME=VALUE ...] [--probe-only]

``yamlboard validate`` reads the YAML only. This script also asks the database, for each report:

1. the probe: the report's SQL inside ``SELECT * ... WHERE 1 = 0``. No row comes back, so it is cheap on any
   database, and it fails when the SQL does not compile there or a field names no column of its result;
2. the default view (skipped with ``--probe-only``): the aggregate a reader sees first, as the board sends it.

``-p NAME=VALUE`` goes to every report that declares ``NAME``; ``-p REPORT_ID:NAME=VALUE`` to that report only, and
wins over the first form. A parameter given neither keeps its ``default``; a required one with no default fails its
report. Every statement runs read-only and is rolled back (``engine.run``).
Exit 1 if any report fails, so a CI job turns red.
"""

from __future__ import annotations

import argparse
import sys
import time

from yamlboard import query as q
from yamlboard.engine import Workspace, columns_for, dialect_of, engine_for, redact, run


def parse_params(items: list[str]) -> dict[str | None, dict[str, str]]:
    """``NAME=VALUE`` under ``None`` (every report), ``ID:NAME=VALUE`` under ``ID``."""
    out: dict[str | None, dict[str, str]] = {}
    for item in items:
        key, sep, value = item.partition("=")
        if not sep or not key:
            raise ValueError(f"expected [REPORT_ID:]NAME=VALUE: {item}")
        rid, colon, name = key.rpartition(":")
        out.setdefault(rid if colon else None, {})[name] = value
    return out


def check(ws: Workspace, params: dict[str | None, dict[str, str]], probe_only: bool) -> list[str]:
    errors = list(ws.errors.values())
    unknown = set(params) - set(ws.reports) - set(ws.errors) - {None}
    errors += [f"-p {rid}:...: no report {rid!r}" for rid in sorted(unknown)]
    for report in ws.reports.values():
        if stray := set(params.get(report.id, {})) - set(report.param_map):  # a typo would test the default
            errors.append(f"report {report.id!r}: no parameter {', '.join(sorted(stray))}")
            continue
        given = {**params.get(None, {}), **params.get(report.id, {})}
        own = {k: v for k, v in given.items() if k in report.param_map}
        start = time.perf_counter()
        try:
            values = q.coerce_parameters(report, own)  # typed, defaults filled in: what the board sends
            engine = engine_for(ws.url(report))
            cmap = columns_for(engine, report, values)  # the probe; raises when a field is no column
            if not probe_only:
                run(engine, q.default_view(report, dialect_of(engine), values, columns_map=cmap))
        except Exception as e:  # noqa: BLE001 — any failure is the report's, reported with the others
            errors.append(f"report {report.id!r}: {redact(str(e))}")  # no secret of the URL in the CI log
            continue
        print(f"ok     {report.id} ({time.perf_counter() - start:.1f} s)")
    return errors


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("reports", help="directory of report YAML files")
    ap.add_argument("--datasources", help="datasources file (default: <reports>/datasources.yml)")
    ap.add_argument("-p", "--param", action="append", default=[], metavar="[REPORT_ID:]NAME=VALUE")
    ap.add_argument("--probe-only", action="store_true", help="skip the default view: the probes return no rows")
    args = ap.parse_args(argv)
    try:
        params = parse_params(args.param)
    except ValueError as e:
        ap.error(str(e))
    errors = check(Workspace.open(args.reports, args.datasources), params, args.probe_only)
    for err in errors:
        print(f"error  {err}", file=sys.stderr)
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
