"""Offline command-line entry point."""

import argparse
import json
import sys
from itertools import pairwise
from pathlib import Path

from .analysis import analyze
from .snapshot import load


def explain(report: dict) -> str:
    nodes = {n["id"]: n for n in report["nodes"]}
    edges = {(e["source"], e["target"]): e["evidence"] for e in report["edges"]}
    findings = report["findings"]
    lines = [
        f"SplitGuard  /  {report['mode']} analysis",
        f"{len(nodes)} tools  |  {len(edges)} directed edges  |  {len(findings)} findings",
    ]
    for finding in findings:
        lines.extend(["", f"{finding['severity'].upper()}  {finding['rule']}  {finding['reason']}"])
        path = finding["path"]
        for i, (source, target) in enumerate(pairwise([*path, None])):
            lines.append("  " + source)
            if "basis" in finding:
                lines.append(f"    {finding['basis']} fragment  {finding['fields'][i]}")
            for signal, fields in nodes[source]["signals"].items():
                lines.append(f"    {signal}  {fields[0]}")
            if target:
                for kind, locations in edges[source, target].items():
                    detail = locations[0]
                    if kind == "schema":
                        # Show the field used for a split phrase when there are several joins.
                        loc = finding.get("fields")
                        detail = next(
                            (
                                d
                                for d in locations
                                if loc
                                and (
                                    d["field"] + "/description" == loc[i]
                                    or d["target_field"] + "/description" == loc[i + 1]
                                )
                            ),
                            detail,
                        )
                    location = detail["owner"] + detail["field"]
                    if "target_field" in detail:
                        location += " -> " + target + detail["target_field"]
                    lines.append(f"    -> {kind}  ({location})")
    if not findings:
        lines.append("No matching patterns. This does not establish safety.")
    else:
        lines.extend(["", "Review these metadata patterns before trusting the tools."])
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Inspect local MCP tool snapshots.")
    scan = parser.add_subparsers(required=True).add_parser(
        "scan", help="Analyze a combined catalog"
    )
    scan.add_argument("snapshots", type=Path, nargs="+", help="Ordered tools/list or bundle files")
    mode = scan.add_mutually_exclusive_group()
    mode.add_argument(
        "--independent",
        dest="mode",
        action="store_const",
        const="independent",
        help="Disable cross-tool rules",
    )
    mode.add_argument(
        "--adjacent",
        dest="mode",
        action="store_const",
        const="adjacent",
        help="Check adjacent descriptions without graph inference",
    )
    scan.set_defaults(mode="combined")
    scan.add_argument("--json", action="store_true", help="Print graph and findings as JSON")
    args = parser.parse_args(argv)
    try:
        report = analyze(load(args.snapshots), mode=args.mode)
        output = json.dumps(report, indent=2) if args.json else explain(report)
        print(output)
        return int(bool(report["findings"]))
    except (ValueError, OSError, RecursionError) as exc:
        print(f"Scan failed: {ascii(str(exc))}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
