#!/usr/bin/env python
"""
Naukri Automation -- Unified CLI

Usage:
    python naukri.py pipeline           Role-by-role exhaustive pipeline (RECOMMENDED)
    python naukri.py pipeline --dry-run Preview without clicking Apply
    python naukri.py pipeline --resume  Resume from last completed role
    python naukri.py scrape             Collect job listings (with pagination)
    python naukri.py filter             Filter & rank data-role jobs
    python naukri.py links              Extract company career-page URLs
    python naukri.py apply              Apply to top jobs in batches
    python naukri.py apply --dry-run    Preview without clicking Apply
    python naukri.py apply --resume     Resume from last checkpoint
    python naukri.py run                Full batch pipeline: scrape -> filter -> apply
    python naukri.py run --resume       Resume an interrupted batch
    python naukri.py status             Show batch + checkpoint status
"""

import argparse
import sys

from utils import init_utf8

init_utf8()

from config import get_config


def cmd_scrape(args):
    """Scrape job listings from Naukri."""
    from naukri_automation import scrape
    config = get_config()
    scrape(config)


def cmd_filter(args):
    """Filter and rank data-role jobs."""
    from filter_top_jobs import filter_jobs
    config = get_config()
    filter_jobs(config)


def cmd_apply(args):
    """Apply to top-ranked jobs."""
    from apply_to_jobs import apply_jobs
    config = get_config()
    apply_jobs(
        dry_run=args.dry_run,
        resume=args.resume,
        config=config,
    )


def cmd_run(args):
    """Run the pipeline (alias for pipeline)."""
    cmd_pipeline(args)


def cmd_pipeline(args):
    """Run the exhaustive role-by-role pipeline."""
    from role_pipeline import run_role_pipeline
    config = get_config()
    roles = getattr(args, "roles", None)
    auto_approve = getattr(args, "auto_approve", False)
    no_scrape = getattr(args, "no_scrape", False)
    run_role_pipeline(
        config,
        dry_run=args.dry_run,
        resume=args.resume,
        roles=roles,
        auto_approve=auto_approve,
        no_scrape=no_scrape,
    )


def cmd_summarize(args):
    """Print a quick summary of applied history — no browser needed."""
    import json
    import os
    import pandas as pd
    config = get_config()

    history_csv = config.paths.applied_history
    if not os.path.exists(history_csv):
        print("No applied history found. Run the pipeline first.")
        return

    df = pd.read_csv(history_csv, dtype=str)
    total = len(df)
    counts = df["status"].value_counts().to_dict() if "status" in df.columns else {}

    print("\n" + "=" * 55)
    print("  NAUKRI AUTOMATION - APPLIED HISTORY SUMMARY")
    print("=" * 55)
    print(f"  Total records:       {total}")
    print(f"  Applied:             {counts.get('applied', 0)}")
    print(f"  Already applied:     {counts.get('already_applied', 0)}")
    print(f"  External redirect:   {counts.get('external_redirect', 0)}")
    print(f"  Needs review:        {counts.get('needs_review', 0)}")
    print(f"  Failed:              {counts.get('failed', 0)}")
    print(f"  Uncertain:           {counts.get('uncertain', 0)}")
    if total > 0:
        rate = counts.get("applied", 0) / total * 100
        print(f"  Success rate:        {rate:.1f}%")

    pipeline_state_file = "data/pipeline_state.json"
    if os.path.exists(pipeline_state_file):
        try:
            with open(pipeline_state_file, encoding="utf-8") as f:
                state = json.load(f)
            print(f"\n  Last pipeline:       {state.get('status', '?')}")
            print(f"  Roles done:          {len(state.get('completed_roles', []))}/{state.get('total_roles', '?')}")
        except Exception:
            pass
    print("=" * 55 + "\n")


def cmd_history(args):
    """Show the last N jobs from applied history as a table."""
    import os
    import pandas as pd
    config = get_config()
    history_csv = config.paths.applied_history
    n = getattr(args, "jobs", 20)
    if not os.path.exists(history_csv):
        print("No applied history found. Run the pipeline first.")
        return
    df = pd.read_csv(history_csv, dtype=str)
    if df.empty:
        print("Applied history is empty.")
        return
    df = df.tail(n).copy()
    # Format timestamp to date only
    if "timestamp" in df.columns:
        df["date"] = df["timestamp"].str[:10]
    print(f"\n{'Date':<12} {'Status':<16} {'Title':<38} {'Company'}")
    print("-" * 90)
    for _, row in df.iterrows():
        print(
            f"{str(row.get('date', row.get('timestamp', ''))):<12} "
            f"{str(row.get('status', '')):<16} "
            f"{str(row.get('title', ''))[:36]:<38} "
            f"{str(row.get('company', ''))[:22]}"
        )
    applied = (df["status"] == "applied").sum() if "status" in df.columns else 0
    print(f"\nShowing last {len(df)} records. Applied: {applied}")
    print(f"Full history: {history_csv}\n")


def cmd_clear_history(args):
    """Wipe applied_history.csv after user confirmation."""
    import os
    config = get_config()
    history_csv = config.paths.applied_history
    if not os.path.exists(history_csv):
        print("No applied history file to clear.")
        return
    import pandas as pd
    df = pd.read_csv(history_csv, dtype=str)
    print(f"⚠️  This will permanently delete {len(df)} records from {history_csv}")
    try:
        confirm = input("Type 'yes' to confirm: ").strip().lower()
    except (EOFError, KeyboardInterrupt):
        print("\nAborted.")
        return
    if confirm == "yes":
        os.remove(history_csv)
        print(f"✓ Applied history cleared ({len(df)} records deleted).")
        print("  Run 'python naukri.py pipeline' to start fresh.")
    else:
        print("Aborted — history unchanged.")


def cmd_status(args):
    """Show pipeline, checkpoint, and history status."""
    import os
    import json
    config = get_config()

    # Pipeline status
    pipeline_state_file = "data/pipeline_state.json"
    if os.path.exists(pipeline_state_file):
        try:
            with open(pipeline_state_file, "r", encoding="utf-8") as f:
                state = json.load(f)
            stats = state.get("stats", {})
            print("=" * 60)
            print("🚀 Role Pipeline State")
            print(f"   Status:           {state.get('status', 'unknown')}")
            print(f"   Completed roles:  {len(state.get('completed_roles', []))}/{state.get('total_roles', 0)}")
            print(f"   ✓ Applied:        {stats.get('total_applied', 0)}")
            print(f"   🔗 External:      {stats.get('total_external', 0)}")
            print("=" * 60 + "\n")
        except Exception:
            pass

    # Checkpoint status
    from checkpoint import print_status
    print_status(config.paths.checkpoint_file)

    # History status
    from history import get_history_summary
    hist = get_history_summary(config.paths.applied_history)
    print("=" * 60)
    print("📜 Persistent Applied History")
    print(f"   History file:     {config.paths.applied_history}")
    print(f"   Total logged:     {hist.get('total', 0)}")
    print(f"   ✓ Applied:        {hist.get('applied', 0)}")
    print(f"   ⚠ Already applied:{hist.get('already_applied', 0)}")
    print("=" * 60 + "\n")


def main():
    parser = argparse.ArgumentParser(
        prog="naukri",
        description="Naukri Job Automation -- scrape, filter, and apply to data-role jobs.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
examples:
  python naukri.py pipeline            Role-by-role exhaustive pipeline (RECOMMENDED)
  python naukri.py pipeline --dry-run  Preview mode — no clicking
  python naukri.py pipeline --resume   Resume from last completed role
  python naukri.py pipeline --auto-approve  Bypass review gate (unattended)
  python naukri.py scrape              Collect listings from Naukri
  python naukri.py filter              Filter & rank data-role jobs
  python naukri.py apply --dry-run     Preview applications without clicking
  python naukri.py apply --resume      Resume an interrupted apply run
  python naukri.py run                 Full batch pipeline: scrape -> filter -> apply
  python naukri.py run --resume        Resume an interrupted batch from last stage
  python naukri.py run --dry-run       Full pipeline in preview mode
  python naukri.py status              Show batch + checkpoint progress

config:
  Edit config.yaml to change roles, locations, scoring, batch sizes, etc.
  Edit .env to set NAUKRI_EMAIL and NAUKRI_PASSWORD.
        """,
    )

    subparsers = parser.add_subparsers(dest="command", help="Command to run")

    # pipeline (RECOMMENDED)
    sp_pipeline = subparsers.add_parser(
        "pipeline",
        help="(RECOMMENDED) Role-by-role exhaustive pipeline: scrape -> apply -> re-filter -> repeat",
    )
    sp_pipeline.add_argument(
        "--dry-run",
        action="store_true",
        help="Navigate to jobs but don't click Apply",
    )
    sp_pipeline.add_argument(
        "--resume",
        action="store_true",
        help="Resume from last completed role",
    )
    sp_pipeline.add_argument(
        "--roles",
        type=str,
        default=None,
        help="Specific role(s) to process (e.g. --roles \"Data Analyst\")",
    )
    sp_pipeline.add_argument(
        "--auto-approve",
        action="store_true",
        help="Bypass human review gate and auto-approve all eligible jobs",
    )
    sp_pipeline.add_argument(
        "--no-scrape",
        action="store_true",
        help="Skip scraping; re-use data already scraped in a previous run",
    )
    sp_pipeline.set_defaults(func=cmd_pipeline)

    # scrape
    sp_scrape = subparsers.add_parser(
        "scrape",
        help="Collect job listings from Naukri (with pagination)",
    )
    sp_scrape.set_defaults(func=cmd_scrape)

    # filter
    sp_filter = subparsers.add_parser(
        "filter",
        help="Filter & rank jobs -- keep only data roles, score by relevance",
    )
    sp_filter.set_defaults(func=cmd_filter)


    # apply
    sp_apply = subparsers.add_parser(
        "apply",
        help="Apply to top-ranked jobs in batches",
    )
    sp_apply.add_argument(
        "--dry-run",
        action="store_true",
        help="Navigate to jobs and find buttons, but don't click Apply",
    )
    sp_apply.add_argument(
        "--resume",
        action="store_true",
        help="Resume from last checkpoint (skip already-processed jobs)",
    )
    sp_apply.set_defaults(func=cmd_apply)

    # run (full batch pipeline)
    sp_run = subparsers.add_parser(
        "run",
        help="Run full batch pipeline: scrape -> filter -> apply",
    )
    sp_run.add_argument(
        "--dry-run",
        action="store_true",
        help="Run full pipeline but don't actually click Apply",
    )
    sp_run.add_argument(
        "--resume",
        action="store_true",
        help="Resume an interrupted batch from the last completed stage",
    )
    sp_run.add_argument(
        "--no-scrape",
        action="store_true",
        help="Skip scraping; re-use already scraped data",
    )
    sp_run.set_defaults(func=cmd_run)

    # summarize
    sp_summarize = subparsers.add_parser(
        "summarize",
        help="Quick summary of applied history and pipeline state (no browser)",
    )
    sp_summarize.set_defaults(func=cmd_summarize)

    # history
    sp_history = subparsers.add_parser(
        "history",
        help="Print last N jobs from applied history as a table",
    )
    sp_history.add_argument(
        "--jobs",
        type=int,
        default=20,
        help="Number of most recent records to show (default: 20)",
    )
    sp_history.set_defaults(func=cmd_history)

    # clear-history
    sp_clear = subparsers.add_parser(
        "clear-history",
        help="Wipe applied_history.csv (resets deduplication state)",
    )
    sp_clear.set_defaults(func=cmd_clear_history)

    # status
    sp_status = subparsers.add_parser(
        "status",
        help="Show batch, checkpoint, and history status",
    )
    sp_status.set_defaults(func=cmd_status)

    args = parser.parse_args()

    if not args.command:
        parser.print_help()
        sys.exit(1)

    args.func(args)


if __name__ == "__main__":
    main()
