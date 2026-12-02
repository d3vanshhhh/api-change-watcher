# -*- coding: utf-8 -*-
"""CLI entry point for api_watcher."""

import sys
import json
import argparse
import os
from pathlib import Path
from collections import defaultdict
from .pipeline import analyze
from .spec_loader import load_spec
from .differ import diff
from .models import Severity


def load_scope_file(scope_path: str) -> set[str]:
    """Load scope file: one normalized op key per line, # comments allowed."""
    scope = set()
    with open(scope_path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line and not line.startswith("#"):
                scope.add(line)
    return scope


def main():
    parser = argparse.ArgumentParser(description="API Change Watcher")
    subparsers = parser.add_subparsers(dest="command", help="Subcommand")
    
    # diff subcommand
    diff_parser = subparsers.add_parser("diff", help="Compare two OpenAPI specs and detect breaking changes")
    diff_parser.add_argument("old", help="Path to old spec YAML")
    diff_parser.add_argument("new", help="Path to new spec YAML")
    diff_parser.add_argument("--scope", help="Path to scope file (one normalized op key per line)")
    diff_parser.add_argument("--severity", choices=["breaking", "warn", "info"], help="Filter by minimum severity")
    diff_parser.add_argument("--json", help="Output JSON to this file (in data/out/)")
    diff_parser.add_argument("--all", action="store_true", help="Print all findings (default: first 60 lines)")
    
    # analyze subcommand
    analyze_parser = subparsers.add_parser("analyze", help="Analyze manifest against specs")
    analyze_parser.add_argument("--old", required=True, help="Path to old spec YAML")
    analyze_parser.add_argument("--new", required=True, help="Path to new spec YAML")
    analyze_parser.add_argument("--manifest", required=True, help="Path to manifest YAML")
    analyze_parser.add_argument("--llm", action="store_true", help="Use LLM chain")
    analyze_parser.add_argument("--simulate-bad-llm", action="store_true", help="Use only MockBadProvider")
    analyze_parser.add_argument("--show-audit", action="store_true", help="Show audit entries")
    analyze_parser.add_argument("--json", metavar="OUT", help="Write JSON report to file")
    
    args = parser.parse_args()
    
    if args.command == "diff":
        return run_diff(args)
    
    elif args.command == "analyze":
        return run_analyze(args)
    
    else:
        parser.print_help()
        sys.exit(1)


def run_diff(args):
    """Execute the diff command."""
    # Load specs
    print(f"Loading {args.old}...", file=sys.stderr)
    old_spec = load_spec(args.old)
    print(f"Loading {args.new}...", file=sys.stderr)
    new_spec = load_spec(args.new)
    
    # Load scope if provided
    scope = None
    if args.scope:
        scope = load_scope_file(args.scope)
        print(f"Loaded scope: {len(scope)} operations", file=sys.stderr)
    
    # Diff
    changeset = diff(old_spec, new_spec, scope)
    
    # Filter by severity if requested
    if args.severity:
        min_sev = Severity(args.severity)
        sev_order = {Severity.breaking: 0, Severity.warn: 1, Severity.info: 2}
        changeset.changes = [c for c in changeset.changes if sev_order[c.severity] <= sev_order[min_sev]]
    
    # Print stats
    print("\n=== SPEC STATS ===")
    print(f"Old spec: approx_union={changeset.old_stats.approx_union_count}, cycles={len(changeset.old_stats.cycle_refs)}, missing_refs={len(changeset.old_stats.missing_refs)}")
    print(f"New spec: approx_union={changeset.new_stats.approx_union_count}, cycles={len(changeset.new_stats.cycle_refs)}, missing_refs={len(changeset.new_stats.missing_refs)}")
    print(f"Skipped unknown type changes: {changeset.skipped_unknown_type_count}")
    if changeset.old_stats.cycle_refs:
        print(f"  Old cycle refs: {changeset.old_stats.cycle_refs}")
    if changeset.new_stats.cycle_refs:
        print(f"  New cycle refs: {changeset.new_stats.cycle_refs}")
    if changeset.old_stats.missing_refs:
        print(f"  Old missing refs: {changeset.old_stats.missing_refs[:5]}" + (" ..." if len(changeset.old_stats.missing_refs) > 5 else ""))
    if changeset.new_stats.missing_refs:
        print(f"  New missing refs: {changeset.new_stats.missing_refs[:5]}" + (" ..." if len(changeset.new_stats.missing_refs) > 5 else ""))
    
    # Count by kind x severity
    print("\n=== CHANGE SUMMARY ===")
    counts = defaultdict(lambda: defaultdict(int))
    for c in changeset.changes:
        counts[c.kind.value][c.severity.value] += 1
    
    # Table
    print(f"{'Kind':<40} {'Breaking':>10} {'Warn':>10} {'Info':>10}")
    print("-" * 73)
    for kind in sorted(counts.keys()):
        b = counts[kind].get("breaking", 0)
        w = counts[kind].get("warn", 0)
        i = counts[kind].get("info", 0)
        print(f"{kind:<40} {b:>10} {w:>10} {i:>10}")
    total_b = sum(counts[k].get("breaking", 0) for k in counts)
    total_w = sum(counts[k].get("warn", 0) for k in counts)
    total_i = sum(counts[k].get("info", 0) for k in counts)
    print("-" * 73)
    print(f"{'TOTAL':<40} {total_b:>10} {total_w:>10} {total_i:>10}")
    
    # Print findings
    print(f"\n=== FINDINGS ({len(changeset.changes)} total) ===")
    if args.all or len(changeset.changes) <= 60:
        for c in changeset.changes:
            tags_str = f" [tags: {', '.join(c.tags)}]" if c.tags else ""
            approx_str = " [approx]" if c.approx else ""
            print(f"[{c.severity.value}] {c.kind.value}: {c.op} -> {c.location} (old={c.old}, new={c.new}){tags_str}{approx_str}")
    else:
        for i, c in enumerate(changeset.changes[:60]):
            tags_str = f" [tags: {', '.join(c.tags)}]" if c.tags else ""
            approx_str = " [approx]" if c.approx else ""
            print(f"[{c.severity.value}] {c.kind.value}: {c.op} -> {c.location} (old={c.old}, new={c.new}){tags_str}{approx_str}")
        print(f"... ({len(changeset.changes) - 60} more)")
    
    # JSON output
    if args.json:
        os.makedirs("data/out", exist_ok=True)
        out_path = Path("data/out") / args.json
        with open(out_path, "w", encoding="utf-8") as f:
            json.dump(changeset.model_dump(), f, indent=2)
        print(f"\nJSON written to {out_path}", file=sys.stderr)
    
    return 0


def run_analyze(args):
    """Execute the analyze command."""
    report = analyze(
        old_path=args.old,
        new_path=args.new,
        manifest_path=args.manifest,
        use_llm=args.llm,
        simulate_bad_llm=args.simulate_bad_llm
    )
    
    # Print summary
    print(f"Summary: blocking={report.summary.blocking} auto_verified={report.summary.auto_verified} "
          f"needs_review={report.summary.needs_review} cannot_fix={report.summary.cannot_fix} "
          f"remaining={report.summary.remaining_after_autofix}")
    
    # Print findings
    for finding in report.findings:
        print(f"{finding.violation.id} | {finding.violation.stream} | {finding.violation.kind} | "
              f"{finding.violation.element} | {finding.status} | {finding.proposal_source} | "
              f"{finding.proposal.new_value if finding.proposal else ''}")
        
        if args.show_audit and finding.audit:
            for audit in finding.audit:
                detail_short = audit.detail[:100] if len(audit.detail) > 100 else audit.detail
                print(f"  audit: {audit.source} | {audit.model} | {audit.outcome} | {detail_short}")
    
    # Write JSON if requested
    if args.json:
        os.makedirs(os.path.dirname(args.json) or ".", exist_ok=True)
        with open(args.json, "w", encoding="utf-8") as f:
            json.dump(report.model_dump(), f, indent=2)
        print(f"\nJSON report written to {args.json}", file=sys.stderr)
    
    return 0


if __name__ == "__main__":
    sys.exit(main())
