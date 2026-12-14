import json
import os
import pytest
from checkpoint import (
    _save,
    load_checkpoint,
    update_job_status,
    get_pending_jobs,
    get_summary,
)


def test_save_and_load_checkpoint(tmp_path):
    cp_path = str(tmp_path / "checkpoint.json")
    data = {
        "created_at": "2026-09-12 12:00:00",
        "jobs": {
            "https://naukri.com/job1": {
                "title": "Data Analyst",
                "company": "ABC Corp",
                "status": "pending",
                "attempts": 0,
            },
            "https://naukri.com/job2": {
                "title": "BI Analyst",
                "company": "XYZ Ltd",
                "status": "applied",
                "attempts": 1,
            },
        },
    }

    # Test save
    _save(data, cp_path)
    assert os.path.exists(cp_path)

    # Test load
    loaded = load_checkpoint(cp_path)
    assert loaded is not None
    assert len(loaded["jobs"]) == 2
    assert loaded["jobs"]["https://naukri.com/job1"]["status"] == "pending"


def test_update_job_status(tmp_path):
    cp_path = str(tmp_path / "checkpoint.json")
    data = {
        "jobs": {
            "https://naukri.com/job1": {
                "title": "Data Analyst",
                "company": "ABC Corp",
                "status": "pending",
                "attempts": 0,
            }
        }
    }
    _save(data, cp_path)

    # Update status
    update_job_status(data, "https://naukri.com/job1", "applied", cp_path)
    loaded = load_checkpoint(cp_path)
    assert loaded["jobs"]["https://naukri.com/job1"]["status"] == "applied"


def test_get_pending_and_summary(tmp_path):
    cp_path = str(tmp_path / "checkpoint.json")
    data = {
        "jobs": {
            "https://naukri.com/job1": {"title": "J1", "company": "C1", "status": "pending"},
            "https://naukri.com/job2": {"title": "J2", "company": "C2", "status": "applied"},
            "https://naukri.com/job3": {"title": "J3", "company": "C3", "status": "expired"},
        }
    }
    pending = get_pending_jobs(data)
    assert len(pending) == 1
    assert pending[0][0] == "https://naukri.com/job1"

    summary = get_summary(data)
    assert summary["total"] == 3
    assert summary["applied"] == 1
    assert summary["expired"] == 1
    assert summary["pending"] == 1
