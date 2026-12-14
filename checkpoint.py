"""
Checkpoint / resume system for crash recovery.

Persists application progress to a JSON file after every job so that a
crashed or interrupted run can be resumed without re-applying.
"""

import hashlib
import json
import os
import shutil
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import pandas as pd

from history import is_already_applied, load_applied_set
from utils import init_utf8

init_utf8()


def _file_hash(path: str) -> str:
    """Return a short SHA-256 hex digest of a file's contents."""
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(8192), b""):
            h.update(chunk)
    return h.hexdigest()[:16]


def create_checkpoint(csv_path: str, checkpoint_path: str,
                      history_path: str = None) -> dict:
    """
    Create a fresh checkpoint from the top-jobs CSV.

    Every job URL is marked as ``"pending"`` unless already found in
    applied history. If a checkpoint already exists for the *same* CSV
    (by hash), it is returned instead so that an interrupted run can be resumed.

    Returns
    -------
    dict
        The checkpoint data structure.
    """
    csv_hash = _file_hash(csv_path)

    # If a checkpoint already exists for the same input, return it
    if os.path.exists(checkpoint_path):
        existing = load_checkpoint(checkpoint_path)
        if existing and existing.get("source_csv_hash") == csv_hash:
            pending = sum(1 for j in existing["jobs"].values()
                         if j["status"] == "pending")
            print(f"♻️  Resuming existing checkpoint "
                  f"({pending} jobs still pending)")
            return existing

    df = pd.read_csv(csv_path)
    applied_urls, applied_pairs = load_applied_set(history_path)

    jobs: Dict[str, dict] = {}
    for _, row in df.iterrows():
        url = str(row.get("url", ""))
        if not url or not url.startswith("http"):
            continue
        title = str(row.get("title", "Unknown"))
        company = str(row.get("company", ""))
        
        # Double-check history
        already = is_already_applied(url, company, title, applied_urls, applied_pairs)
        status = "already_applied" if already else "pending"

        jobs[url] = {
            "title": title,
            "company": company,
            "rank": int(row.get("rank", 0)),
            "status": status,
            "timestamp": datetime.now().isoformat() if already else None,
            "error": None,
        }

    checkpoint = {
        "run_id": datetime.now().isoformat(),
        "source_csv": csv_path,
        "source_csv_hash": csv_hash,
        "created_at": datetime.now().isoformat(),
        "updated_at": datetime.now().isoformat(),
        "jobs": jobs,
    }

    _save(checkpoint, checkpoint_path)
    print(f"✓ Checkpoint created — {len(jobs)} jobs marked as pending")
    return checkpoint


def load_checkpoint(checkpoint_path: str) -> Optional[dict]:
    """Load an existing checkpoint file, or return None."""
    if not os.path.exists(checkpoint_path):
        return None
    try:
        with open(checkpoint_path, "r", encoding="utf-8") as f:
            return json.load(f)
    except (json.JSONDecodeError, OSError):
        return None


def update_job_status(checkpoint: dict, url: str, status: str,
                      checkpoint_path: str, error: str = None) -> None:
    """
    Update the status of a single job and persist immediately.

    Parameters
    ----------
    checkpoint : dict
        The checkpoint data structure (mutated in place).
    url : str
        Job URL (key into ``checkpoint["jobs"]``).
    status : str
        One of: "applied", "already_applied", "external_redirect",
        "needs_review", "uncertain", "failed".
    checkpoint_path : str
        Where to write the updated checkpoint.
    error : str, optional
        Error message on failure.
    """
    if url in checkpoint["jobs"]:
        checkpoint["jobs"][url]["status"] = status
        checkpoint["jobs"][url]["timestamp"] = datetime.now().isoformat()
        if error:
            checkpoint["jobs"][url]["error"] = error
        checkpoint["updated_at"] = datetime.now().isoformat()
        _save(checkpoint, checkpoint_path)
    else:
        print(f"⚠️  Checkpoint: URL not found, status '{status}' not saved: {url[:80]}")


def get_pending_jobs(checkpoint: dict) -> List[Tuple[str, dict]]:
    """Return list of (url, job_info) for jobs not yet attempted."""
    return [
        (url, info)
        for url, info in checkpoint["jobs"].items()
        if info["status"] == "pending"
    ]


def get_summary(checkpoint: dict) -> dict:
    """Return counts grouped by status."""
    summary: Dict[str, int] = {}
    for info in checkpoint["jobs"].values():
        status = info["status"]
        summary[status] = summary.get(status, 0) + 1
    summary["total"] = len(checkpoint["jobs"])
    return summary


def archive_checkpoint(checkpoint_path: str) -> None:
    """Move completed checkpoint to logs/checkpoints/ with timestamp."""
    if not os.path.exists(checkpoint_path):
        return
    archive_dir = os.path.join(os.path.dirname(checkpoint_path), "checkpoints")
    os.makedirs(archive_dir, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    archive_path = os.path.join(archive_dir, f"checkpoint_{ts}.json")
    shutil.copy2(checkpoint_path, archive_path)
    os.remove(checkpoint_path)
    print(f"📦 Checkpoint archived to {archive_path}")


def print_status(checkpoint_path: str) -> None:
    """Pretty-print the current checkpoint status."""
    cp = load_checkpoint(checkpoint_path)
    if not cp:
        print("ℹ️  No active checkpoint found.")
        return

    summary = get_summary(cp)
    print(f"\n{'='*60}")
    print(f"📋 Checkpoint Status")
    print(f"   Run ID:   {cp['run_id']}")
    print(f"   Created:  {cp['created_at']}")
    print(f"   Updated:  {cp['updated_at']}")
    print(f"   Source:   {cp['source_csv']}")
    print(f"{'='*60}")
    print(f"   Total jobs:        {summary.get('total', 0)}")
    print(f"   ✓ Applied:         {summary.get('applied', 0)}")
    print(f"   ⚠ Already applied: {summary.get('already_applied', 0)}")
    print(f"   🔗 External:       {summary.get('external_redirect', 0)}")
    print(f"   📝 Needs review:   {summary.get('needs_review', 0)}")
    print(f"   ❓ Uncertain:      {summary.get('uncertain', 0)}")
    print(f"   ✗ Failed:          {summary.get('failed', 0)}")
    print(f"   ⏳ Pending:        {summary.get('pending', 0)}")
    print(f"{'='*60}\n")


def _save(checkpoint: dict, path: str) -> None:
    """Atomically write checkpoint to disk."""
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp_path = path + ".tmp"
    with open(tmp_path, "w", encoding="utf-8") as f:
        json.dump(checkpoint, f, indent=2, ensure_ascii=False)
    try:
        os.replace(tmp_path, path)
    except OSError:
        # Fallback for locked files or non-NTFS filesystems
        shutil.copy2(tmp_path, path)
        try:
            os.remove(tmp_path)
        except OSError:
            pass
