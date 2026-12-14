"""
Role-by-Role Exhaustive Application Pipeline.

Processes each configured role sequentially:
  1. Scrape one role across all locations
  2. Filter → Top 50 → Apply → Separate external jobs → Re-filter → Repeat
  3. Save external jobs as CSV/HTML reports
  4. Move to next role

Usage:
    python naukri.py pipeline
    python naukri.py pipeline --dry-run
    python naukri.py pipeline --resume
"""

import json
import os
import random
import shutil
import time
from datetime import datetime

import pandas as pd
from playwright.sync_api import sync_playwright

from auth import login_to_naukri
from config import get_config
from naukri_automation import scrape_single_role
from filter_top_jobs import filter_eligible_jobs, _print_skill_gap
from apply_to_jobs import apply_batch
from save_external_jobs import save_external_jobs, save_role_external_summary
from history import record_applied_job
from notifier import notify, notify_error
from utils import (
    init_utf8,
    log,
    STEALTH_BROWSER_ARGS,
    STEALTH_IGNORE_DEFAULT_ARGS,
    apply_stealth,
)

init_utf8()

# ── Pipeline state file ──────────────────────────────────────────────────

PIPELINE_STATE_FILE = "data/pipeline_state.json"


def _load_pipeline_state():
    """Load pipeline resume state, or None."""
    if not os.path.exists(PIPELINE_STATE_FILE):
        return None
    try:
        with open(PIPELINE_STATE_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    except (json.JSONDecodeError, OSError):
        return None


def _save_pipeline_state(state):
    """Save pipeline state atomically."""
    os.makedirs(os.path.dirname(PIPELINE_STATE_FILE) or ".", exist_ok=True)
    tmp = PIPELINE_STATE_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(state, f, indent=2, ensure_ascii=False)
    try:
        os.replace(tmp, PIPELINE_STATE_FILE)
    except OSError:
        shutil.copy2(tmp, PIPELINE_STATE_FILE)
        try:
            os.remove(tmp)
        except OSError:
            pass


def _clear_pipeline_state():
    """Remove pipeline state after successful completion."""
    if os.path.exists(PIPELINE_STATE_FILE):
        os.remove(PIPELINE_STATE_FILE)


# ── Main pipeline ────────────────────────────────────────────────────────


def run_role_pipeline(config=None, dry_run=False, resume=False, roles=None,
                      auto_approve=False, no_scrape=False):
    """
    Run the exhaustive role-by-role application pipeline.

    For each role:
      1. Scrape across all locations (unless no_scrape=True)
      2. Batch cycle: filter -> top 50 -> apply -> separate external -> repeat
      3. Save external jobs report
      4. Move to next role

    Parameters
    ----------
    config : Config, optional
    dry_run : bool
        If True, navigate to jobs but don't click Apply.
    resume : bool
        If True, resume from the last completed role.
    roles : list[str] or str, optional
        Specific role(s) to process instead of all configured roles.
    auto_approve : bool
        Kept for CLI compatibility; review gate is fully removed.
    no_scrape : bool
        If True, skip scraping and load the last scraped CSV from disk.
    """
    if config is None:
        config = get_config()

    if roles is None:
        roles = config.search.roles
    elif isinstance(roles, str):
        roles = [r.strip() for r in roles.split(",") if r.strip()]

    locations = config.search.locations
    max_pages = config.search.pages_per_role
    delay = config.search.delay_between_searches
    top_n = config.filter.top_n
    log_file = config.paths.log_file

    mode = "[DRY RUN] " if dry_run else ""
    _pipeline_start = time.time()

    # ── Determine starting role (resume support) ──
    start_role_idx = 0
    if resume:
        state = _load_pipeline_state()
        if state and state.get("status") == "in_progress":
            completed = set(state.get("completed_roles", []))
            for i, role in enumerate(roles):
                if role not in completed:
                    start_role_idx = i
                    break
            else:
                start_role_idx = len(roles)  # All done
            log(f"♻️  Resuming pipeline from role {start_role_idx + 1}: "
                f"{roles[start_role_idx] if start_role_idx < len(roles) else 'DONE'}",
                log_file)
        else:
            log("ℹ️  No pipeline state found — starting fresh", log_file)

    # ── Pipeline state ──
    pipeline_state = {
        "pipeline_id": datetime.now().strftime("pipeline_%Y%m%d_%H%M%S"),
        "status": "in_progress",
        "started_at": datetime.now().isoformat(),
        "completed_roles": [],
        "total_roles": len(roles),
        "stats": {
            "total_scraped": 0,
            "total_applied": 0,
            "total_external": 0,
            "total_already_applied": 0,
            "total_failed": 0,
        },
    }
    if resume:
        old_state = _load_pipeline_state()
        if old_state and old_state.get("status") == "in_progress":
            pipeline_state = old_state

    _save_pipeline_state(pipeline_state)

    # ── Header ──
    print("\n" + "=" * 70)
    print(f"  {mode}NAUKRI ROLE-BY-ROLE EXHAUSTIVE PIPELINE")
    print(f"  Roles: {len(roles)} | Locations: {', '.join(locations)} | "
          f"Pages/role: {max_pages}")
    print("=" * 70)

    # ── Pre-warm the applied-history cache (one disk read for entire run) ──
    from history import load_applied_set
    load_applied_set(config.paths.applied_history)

    # ── Global processed URLs (cross-role dedup) ──
    global_processed_urls: set = set()
    with sync_playwright() as p:
        context = p.chromium.launch_persistent_context(
            config.browser.profile_dir,
            headless=config.browser.headless,
            viewport={
                "width": config.browser.viewport_width,
                "height": config.browser.viewport_height,
            },
            args=STEALTH_BROWSER_ARGS,
            ignore_default_args=STEALTH_IGNORE_DEFAULT_ARGS,
        )
        apply_stealth(context)
        page = context.pages[0] if context.pages else context.new_page()

        # Login once
        login_to_naukri(
            page,
            email=config.naukri_email,
            password=config.naukri_password,
            log_file=log_file,
        )

        # ── Process each role ──
        for role_idx in range(start_role_idx, len(roles)):
            role = roles[role_idx]

            print(f"\n{'━' * 70}")
            print(f"  ROLE {role_idx + 1}/{len(roles)}: {role}")
            print(f"{'━' * 70}")
            log(f"\n🎯 Starting role: {role} "
                f"({role_idx + 1}/{len(roles)})", log_file)

            # ── Browser-crash retry loop (max 2 attempts per role) ──
            for _browser_attempt in range(2):
                try:
                    # -- Step 1: Scrape (or load from cache) --
                    if no_scrape:
                        scraped_csv = config.paths.scraped_jobs
                        if os.path.exists(scraped_csv):
                            _all = pd.read_csv(scraped_csv)
                            scraped_df = _all[
                                _all["title"].str.lower().str.contains(
                                    role.lower().split()[0], na=False
                                )
                            ].copy()
                            log(f"  [no-scrape] {len(scraped_df)} rows for '{role}' from cache", log_file)
                        else:
                            log(f"  [no-scrape] No CSV at {scraped_csv} -- skipping '{role}'", log_file)
                            scraped_df = pd.DataFrame()
                    else:
                        log(f"\n  Scraping '{role}' across "
                            f"{len(locations)} locations x {max_pages} pages...",
                            log_file)
                        scraped_df = scrape_single_role(
                            page, role, locations,
                            max_pages=max_pages, delay=delay,
                            scrape_full_description=config.search.scrape_full_description,
                            max_description_scrapes=config.search.max_description_scrapes,
                            log_file=log_file,
                        )

                    if scraped_df.empty:
                        log(f"  ✗ No jobs found for '{role}' — skipping", log_file)
                        pipeline_state["completed_roles"].append(role)
                        _save_pipeline_state(pipeline_state)
                        break

                    scraped_count = len(scraped_df)
                    pipeline_state["stats"]["total_scraped"] += scraped_count
                    log(f"  📊 Scraped {scraped_count} jobs for '{role}'", log_file)

                    # ── Step 2: Batch cycle ──
                    processed_urls: set = set()  # per-role processed set
                    all_external_jobs = []
                    all_missing_skills: list = []   # accumulated across batches for gap report
                    batch_num = 0
                    role_applied = 0
                    role_external = 0

                    while True:
                        batch_num += 1
                        log(f"\n  {'─' * 50}", log_file)
                        log(f"  📦 Batch {batch_num} for '{role}'", log_file)

                        # Filter eligible jobs (exclude per-role + globally seen URLs)
                        eligible_df = filter_eligible_jobs(
                            scraped_df, config,
                            exclude_urls=processed_urls | global_processed_urls,
                            top_n=top_n,
                        )

                        if eligible_df.empty:
                            log(f"  ✓ No more eligible jobs for '{role}' — "
                                f"role exhausted after {batch_num - 1} batches",
                                log_file)
                            break

                        log(f"  📋 {len(eligible_df)} eligible jobs in this batch",
                            log_file)

                        # Print batch summary
                        for _, row in eligible_df.head(5).iterrows():
                            log(f"     #{row['rank']}: {row['title'][:40]} @ "
                                f"{str(row['company'])[:20]} "
                                f"(score: {row['match_score']})", log_file)
                        if len(eligible_df) > 5:
                            log(f"     ... and {len(eligible_df) - 5} more", log_file)

                        # Mark ALL batch URLs as processed (per-role + globally)
                        approved_df = eligible_df
                        for url_val in eligible_df["url"].tolist():
                            processed_urls.add(str(url_val))
                            global_processed_urls.add(str(url_val))

                        if approved_df.empty:
                            log(f"  ⏭️  Batch {batch_num} has 0 eligible jobs — moving on", log_file)
                            continue

                        # Apply to batch
                        results = apply_batch(
                            page, approved_df, config,
                            dry_run=dry_run, log_file=log_file,
                        )

                        # ── Categorize results ──
                        applied_count = len(results.get("applied", []))
                        external_count = len(results.get("external_redirect", []))
                        already_count = len(results.get("already_applied", []))
                        failed_count = (
                            len(results.get("failed", []))
                            + len(results.get("uncertain", []))
                            + len(results.get("needs_review", []))
                            + len(results.get("expired", []))
                        )

                        role_applied += applied_count
                        role_external += external_count

                        # Track external jobs
                        if results.get("external_redirect"):
                            all_external_jobs.extend(results["external_redirect"])
                            save_external_jobs(
                                results["external_redirect"],
                                role, batch_num=batch_num,
                                log_file=log_file,
                            )

                        # Collect missing_skills for the role-level gap report
                        if "missing_skills" in eligible_df.columns:
                            all_missing_skills.extend(
                                eligible_df["missing_skills"].fillna("").tolist()
                            )

                        # Batch summary
                        log(f"\n  📊 Batch {batch_num} results:", log_file)
                        log(f"     ✓ Applied:          {applied_count}", log_file)
                        log(f"     🔗 External:        {external_count}", log_file)
                        log(f"     ⚠ Already applied:  {already_count}", log_file)
                        log(f"     ✗ Failed/other:     {failed_count}", log_file)
                        log(f"     Total processed:    {len(processed_urls)}/{scraped_count}",
                            log_file)

                        # Update pipeline stats
                        pipeline_state["stats"]["total_applied"] += applied_count
                        pipeline_state["stats"]["total_external"] += external_count
                        pipeline_state["stats"]["total_already_applied"] += already_count
                        pipeline_state["stats"]["total_failed"] += failed_count
                        _save_pipeline_state(pipeline_state)

                    # ── Step 3: Save role-level external job summary ──
                    if all_external_jobs:
                        save_role_external_summary(
                            all_external_jobs, role, log_file=log_file,
                        )

                    # ── Skill Gap Report for this role ──
                    if all_missing_skills:
                        _print_skill_gap(
                            pd.Series(all_missing_skills),
                            label=f"'{role}' ({batch_num} batch(es))",
                        )

                    # ── Role complete ──
                    pipeline_state["completed_roles"].append(role)
                    _save_pipeline_state(pipeline_state)

                    log(f"\n  ✅ Role '{role}' complete:", log_file)
                    log(f"     Scraped:   {scraped_count}", log_file)
                    log(f"     Applied:   {role_applied}", log_file)
                    log(f"     External:  {role_external}", log_file)
                    log(f"     Batches:   {batch_num - 1 if batch_num > 1 else batch_num}",
                        log_file)
                    break  # role succeeded — exit retry loop

                except Exception as role_err:
                    err_str = str(role_err).lower()
                    is_crash = any(k in err_str for k in (
                        "wsarecv", "stream reading", "disconnected",
                        "target closed", "browser has been closed",
                        "connection reset", "connection aborted",
                        "browsercontext",
                    ))
                    if is_crash and _browser_attempt == 0:
                        log(
                            f"  ⚡ Browser connection dropped during '{role}' "
                            f"— relaunching and retrying...",
                            log_file,
                        )
                        time.sleep(5)
                        try:
                            context.close()
                        except Exception:
                            pass
                        context, page = _relaunch_browser(p, config, log_file)
                        # continue to attempt 2
                    else:
                        log(
                            f"  ✗ Role '{role}' failed after {_browser_attempt + 1} "
                            f"attempt(s): {role_err}",
                            log_file,
                        )
                        pipeline_state["completed_roles"].append(role)
                        _save_pipeline_state(pipeline_state)
                        break  # give up on this role, move to next

        # ── Close browser ──
        try:
            context.close()
        except Exception:
            pass

    # ── Pipeline complete ──
    pipeline_state["status"] = "completed"
    pipeline_state["completed_at"] = datetime.now().isoformat()
    _save_pipeline_state(pipeline_state)

    stats = pipeline_state["stats"]
    print(f"\n{'=' * 70}")
    print(f"  {mode}PIPELINE COMPLETE")
    print(f"{'=' * 70}")
    print(f"  Roles processed:    {len(pipeline_state['completed_roles'])}/{len(roles)}")
    print(f"  Total scraped:      {stats['total_scraped']}")
    print(f"  Total applied:      {stats['total_applied']}")
    print(f"  Total external:     {stats['total_external']}")
    print(f"  Total already:      {stats['total_already_applied']}")
    print(f"  Total failed:       {stats['total_failed']}")
    print(f"{'=' * 70}")
    log(f"\n✓ Pipeline finished — {stats['total_applied']} direct applications, "
        f"{stats['total_external']} external jobs saved", log_file)

    # ── Send completion notification (Telegram / Discord) ───────────────────────
    if not dry_run:
        duration_min = (time.time() - _pipeline_start) / 60
        notify(
            total_applied=stats["total_applied"],
            total_scraped=stats["total_scraped"],
            total_external=stats["total_external"],
            total_already=stats["total_already_applied"],
            total_failed=stats["total_failed"],
            roles_done=len(pipeline_state["completed_roles"]),
            total_roles=len(roles),
            duration_minutes=duration_min,
        )


if __name__ == "__main__":
    run_role_pipeline()
