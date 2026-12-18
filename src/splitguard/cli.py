"""Command-line entry point for snapshots and loopback discovery."""

import argparse
import json
import sys
from itertools import pairwise
from pathlib import Path

from .analysis import analyze
from .live import DEFAULT_PORT, HOST, discover
from .pins import compare, manifest, read_lock, write_lock
from .snapshot import read_catalog


def explain(report: dict) -> str:
    nodes = {n["id"]: n for n in report["nodes"]}
    edges = {(e["source"], e["target"]): e["evidence"] for e in report["edges"]}
    findings = report["findings"]
    lines = [
        f"SplitGuard  /  {report['mode']} analysis",
        f"{len(nodes)} tools  |  {len(edges)} directed edges  |  {len(findings)} findings",
    ]
    if "endpoint" in report:
        lines.append("MCP discovery  |  " + report["endpoint"])
    if "approval" in report:
        lines.append("Approval  |  " + report["approval"])
        for item in report.get("changes", []):
            label = f"{item['scope']} {item['change']} {item.get('id', '')}".rstrip()
            if "fields" in item:
                label += "  (" + ", ".join(item["fields"]) + ")"
            lines.append("  " + label)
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
    if report.get("changes"):
        lines.extend(["", "Review the changes against the approved capture before use."])
    elif not findings:
        lines.append("No matching patterns. This does not establish safety.")
    else:
        lines.extend(["", "Review these metadata patterns before trusting the tools."])
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Inspect saved or local MCP tool definitions.")
    commands = parser.add_subparsers(required=True, dest="command")
    scan = commands.add_parser("scan", help="Analyze a combined catalog")
    pin = commands.add_parser("pin", help="Record a reviewed catalog in a new lock file")
    verify = commands.add_parser("verify", help="Compare with an approved lock and scan again")
    demo = commands.add_parser("demo-server", help="Start the two-session mock on 127.0.0.1")
    for command in (demo, pin, verify):
        command.add_argument("--port", type=int, help=f"Loopback port (default {DEFAULT_PORT})")
    for command in (scan, pin, verify):
        command.add_argument(
            "snapshots",
            type=Path,
            nargs="+" if command is scan else "*",
            help="Ordered tools/list or bundle files",
        )
        command.add_argument("--json", action="store_true", help="Print a structured report")
        command.set_defaults(mode="combined")
    for command in (pin, verify):
        command.add_argument("--lock", required=True, type=Path, help="Local approval file")
        command.add_argument(
            "--live", action="store_true", help="Discover tools at 127.0.0.1 on /mcp"
        )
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
    args = parser.parse_args(argv)
    port = getattr(args, "port", None)
    live = getattr(args, "live", False)
    if port is not None and not 1 <= port <= 65535:
        parser.error("port must be between 1 and 65535")
    if args.command in ("pin", "verify"):
        if live == bool(args.snapshots):
            parser.error("choose either --live or one or more snapshots")
        if port is not None and not live:
            parser.error("--port requires --live")
    port = port or DEFAULT_PORT
    try:
        if args.command == "demo-server":
            from .demo import serve

            serve(port)
            return 0
        # A mistyped lock path should not consume the first session.
        approved = read_lock(args.lock) if args.command == "verify" else None
        if live and args.command == "pin":
            if args.lock.exists() or args.lock.is_symlink():
                raise ValueError("lock already exists, choose a new path after review")
            if not args.lock.parent.is_dir():
                raise ValueError("lock directory does not exist")
        catalog = discover(port) if live else read_catalog(args.snapshots)
        report = analyze(catalog.tools, mode=args.mode)
        if live:
            report["endpoint"] = f"http://{HOST}:{port}/mcp"
        if args.command == "pin":
            if report["findings"]:
                report["approval"] = "refused"
            else:
                write_lock(args.lock, manifest(catalog))
                report["approval"] = "created"
        elif approved is not None:
            report["changes"] = compare(approved, manifest(catalog))
            report["approval"] = "changed" if report["changes"] else "unchanged"
        output = json.dumps(report, indent=2) if args.json else explain(report)
        print(output)
        return int(bool(report["findings"] or report.get("changes")))
    except (ValueError, OSError, RecursionError) as exc:
        print(f"Scan failed: {ascii(str(exc))}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
