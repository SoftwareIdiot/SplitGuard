"""Command-line entry point for snapshots and loopback discovery."""

import argparse
import json
import sys
from contextlib import closing, nullcontext
from itertools import pairwise
from pathlib import Path

from .analysis import analyze
from .live import DEFAULT_PORT, HOST, MAX_CHECKS, observe
from .pins import compare, manifest, read_lock, write_lock
from .snapshot import read_catalog


def explain(report: dict) -> str:
    def count(items, noun):
        return f"{len(items)} {noun}" + ("" if len(items) == 1 else "s")

    nodes = {n["id"]: n for n in report["nodes"]}
    edges = {(e["source"], e["target"]): e["evidence"] for e in report["edges"]}
    findings = report["findings"]
    lines = [
        f"SplitGuard  /  {report['mode']} analysis",
        "  |  ".join(
            [count(nodes, "tool"), count(edges, "directed edge"), count(findings, "finding")]
        ),
    ]
    if "endpoint" in report:
        lines.append("MCP discovery  |  " + report["endpoint"])
    if "checks_completed" in report:
        lines.append(
            f"Checked {report['checks_completed']} of {report['checks_requested']} "
            "tool lists in one session"
        )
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
            if source in finding.get("format_controls", []):
                lines.append(f"    Unicode format controls in {finding['fields'][i]}")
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
                                    loc[i].startswith(d["field"] + "/")
                                    or loc[i + 1].startswith(d["target_field"] + "/")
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
    proxy = commands.add_parser("proxy", help="Guard a single local stdio MCP server")
    proxy.add_argument("--lock", required=True, type=Path, help="Reviewed single-server approval")
    proxy.add_argument(
        "--enforce", action="store_true", help="Block unapproved tools (default audit only)"
    )
    proxy.add_argument("--audit-log", type=Path, help="Create a new private JSONL decision log")
    proxy.add_argument("server", nargs=argparse.REMAINDER, help="-- executable [args ...]")
    scan = commands.add_parser("scan", help="Analyze a combined catalog")
    pin = commands.add_parser("pin", help="Record a reviewed catalog in a new lock file")
    verify = commands.add_parser("verify", help="Compare with an approved lock and scan again")
    demo = commands.add_parser("demo-server", help="Start the discovery mock on 127.0.0.1")
    demo.add_argument(
        "--change-on-refresh", action="store_true", help="Change on the second list in each session"
    )
    verify.add_argument(
        "--checks",
        type=int,
        choices=range(1, MAX_CHECKS + 1),
        help="Check this many lists in one live session, one second apart (default 1)",
    )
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
    if args.command == "proxy":
        from .proxy import run_proxy

        if len(args.server) < 2 or args.server[0] != "--":
            parser.error("proxy requires -- followed by a local server command")
        return run_proxy(args)
    port = getattr(args, "port", None)
    live = getattr(args, "live", False)
    checks = getattr(args, "checks", None)
    if checks is not None and not live:
        parser.error("--checks requires --live")
    checks = checks or 1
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

            serve(port, change_on_refresh=args.change_on_refresh)
            return 0
        # A mistyped lock path should not consume the first session.
        approved = read_lock(args.lock) if args.command == "verify" else None
        if live and args.command == "pin":
            if args.lock.exists() or args.lock.is_symlink():
                raise ValueError("lock already exists, choose a new path after review")
            if not args.lock.parent.is_dir():
                raise ValueError("lock directory does not exist")
        source = (
            closing(observe(port, checks)) if live else nullcontext([read_catalog(args.snapshots)])
        )
        with source as captures:
            for index, catalog in enumerate(captures, 1):
                report = analyze(catalog.tools, mode=args.mode)
                if checks > 1:
                    report.update(checks_completed=index, checks_requested=checks)
                if approved is not None:
                    report["changes"] = compare(approved, manifest(catalog))
                    report["approval"] = "changed" if report["changes"] else "unchanged"
                if report["findings"] or report.get("changes"):
                    break
        if live:
            report["endpoint"] = f"http://{HOST}:{port}/mcp"
        if args.command == "pin":
            if report["findings"]:
                report["approval"] = "refused"
            else:
                write_lock(args.lock, manifest(catalog))
                report["approval"] = "created"
        output = json.dumps(report, indent=2) if args.json else explain(report)
        print(output)
        return int(bool(report["findings"] or report.get("changes")))
    except (ValueError, OSError, RecursionError) as exc:
        print(f"Scan failed: {ascii(str(exc))}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
