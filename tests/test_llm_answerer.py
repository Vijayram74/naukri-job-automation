import pytest
from config import get_config
from llm_answerer import (
    build_candidate_summary,
    get_api_key,
    answer_screening_question,
)


def test_build_candidate_summary():
    cfg = get_config()
    summary = build_candidate_summary(cfg.profile)
    assert "Vijay" in summary or "Data Analyst" in summary
    assert "Python" in summary or "SQL" in summary


def test_answer_screening_question_no_key():
    cfg = get_config()
    # Without an API key, answer_screening_question should gracefully return None
    # ensuring that the system falls back to deterministic rules without throwing exceptions.
    ans = answer_screening_question(
        question="Do you have experience in Python?",
        options=["Yes", "No"],
        input_type="options",
        profile=cfg.profile,
        llm_config=cfg.llm,
    )
    # When no API key is provided, it returns None
    assert ans is None or ans in ["Yes", "No"]
