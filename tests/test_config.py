import os
import pytest
from config import get_config, load_config


def test_config_defaults():
    cfg = get_config()
    assert cfg.search.pages_per_role in (3, 4)
    assert set(cfg.search.locations) == {"Pune", "Hyderabad", "Bangalore"}
    assert len(cfg.search.roles) >= 10, "Expected at least 10 configured roles"
    assert cfg.filter.top_n > 0
    assert (
        cfg.filter.weight_skill
        + cfg.filter.weight_recency
        + cfg.filter.weight_experience
        + cfg.filter.weight_freshness
    ) == pytest.approx(1.0)


def test_structured_profile_and_llm_config():
    cfg = get_config()
    assert isinstance(cfg.profile.structured_profile, dict)
    assert "technical_skills" in cfg.profile.structured_profile
    assert cfg.llm.enabled is True
    assert cfg.llm.provider in ("openrouter", "openai", "groq", "ollama")


def test_search_roles_coverage():
    """Verify all configured roles produce valid URL slugs.

    Note: We no longer assert an exact role list here — the list is
    maintained in config.yaml and can grow freely.  The only invariants
    that matter are:
      1. Every role produces a non-empty, well-formed URL slug.
      2. No duplicate roles.
      3. Core must-have roles are present.
    """
    from utils import build_slug

    cfg = get_config()
    roles = cfg.search.roles
    assert len(roles) >= 10, "Expected at least 10 roles"

    # No duplicates
    assert len(roles) == len(set(roles)), "Duplicate roles found in config"

    # Core roles must always be present
    core_roles = {
        "Data Analyst",
        "Business Analyst",
        "MIS Analyst",
        "Reporting Analyst",
        "BI Analyst",
    }
    for core in core_roles:
        assert core in roles, f"Core role '{core}' is missing from config"

    # Every role must produce a valid URL slug
    for role in roles:
        slug = build_slug(role)
        assert len(slug) > 0, f"Role '{role}' produced an empty slug"
        assert not slug.startswith("-") and not slug.endswith("-"), (
            f"Role '{role}' produced a slug with leading/trailing dashes: '{slug}'"
        )

