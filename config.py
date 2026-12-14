"""
Centralized configuration loader.

Reads config.yaml + .env and exposes a single Config object.
All other modules import from here instead of defining their own constants.
"""

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List

import yaml
from dotenv import load_dotenv

# ---------------------------------------------------------------------------
# Load .env for credentials
# ---------------------------------------------------------------------------
load_dotenv()

_CONFIG_FILE = Path(__file__).parent / "config.yaml"


@dataclass
class SearchConfig:
    roles: List[str] = field(default_factory=list)
    locations: List[str] = field(default_factory=lambda: ["Bangalore"])
    pages_per_role: int = 3
    delay_between_searches: int = 3
    scrape_full_description: bool = False
    max_description_scrapes: int = 50


@dataclass
class FilterConfig:
    max_days_old: int = 7
    top_n: int = 50
    data_role_keywords: List[str] = field(default_factory=list)
    skill_weights: Dict[str, int] = field(default_factory=dict)
    seniority_penalty_keywords: List[str] = field(default_factory=list)
    exclude_keywords: List[str] = field(default_factory=list)
    weight_skill: float = 0.50
    weight_recency: float = 0.25
    weight_experience: float = 0.15
    weight_freshness: float = 0.10


@dataclass
class ApplyConfig:
    batch_size: int = 10
    delay_between_jobs: int = 8
    delay_between_batches: int = 300
    screenshot_on_failure: bool = True
    max_chatbot_turns: int = 15


@dataclass
class BrowserConfig:
    profile_dir: str = "naukri_profile"
    headless: bool = False
    viewport_width: int = 1400
    viewport_height: int = 900


@dataclass
class PathsConfig:
    scraped_jobs: str = "data/naukri_jobs.csv"
    top_jobs: str = "data/top_50_jobs.csv"
    applied_history: str = "data/applied_history.csv"
    log_file: str = "logs/application_log.txt"
    progress_csv: str = "logs/application_progress.csv"
    checkpoint_file: str = "logs/checkpoint.json"
    screenshot_dir: str = "logs/screenshots"


@dataclass
class ProfileConfig:
    gender: str = "Male"
    current_ctc_lacs: str = "0"
    expected_ctc_lacs: str = "4"
    notice_period_days: str = "0"
    notice_period_text: str = "15 Days"
    experience_years: str = "0"
    default_yes_no: str = "Yes"
    structured_profile: dict = field(default_factory=dict)
    # Skills the candidate actually has — used for skill-gap analysis.
    # Keys must match the lowercase keys in filter.skill_weights.
    candidate_skills: List[str] = field(default_factory=list)
    # Optional short recruiter note pre-filled after clicking Apply.
    # Leave blank to use the built-in default template.
    cover_letter_note: str = ""


@dataclass
class LLMConfig:
    enabled: bool = True
    provider: str = "ollama"
    model: str = "qwen2.5:14b"
    temperature: float = 0.0
    api_key: str = ""



@dataclass
class Config:
    search: SearchConfig = field(default_factory=SearchConfig)
    filter: FilterConfig = field(default_factory=FilterConfig)
    apply: ApplyConfig = field(default_factory=ApplyConfig)
    browser: BrowserConfig = field(default_factory=BrowserConfig)
    paths: PathsConfig = field(default_factory=PathsConfig)
    profile: ProfileConfig = field(default_factory=ProfileConfig)
    llm: LLMConfig = field(default_factory=LLMConfig)
    # Credentials from .env (never stored in config.yaml)
    naukri_email: str = ""
    naukri_password: str = ""


def load_config(config_path: str = None) -> Config:
    """
    Load configuration from YAML file and merge with .env credentials.

    Parameters
    ----------
    config_path : str, optional
        Path to config YAML.  Defaults to ``config.yaml`` next to this file.

    Returns
    -------
    Config
        Fully populated configuration object.
    """
    path = Path(config_path) if config_path else _CONFIG_FILE

    if not path.exists():
        print(f"⚠️  Config file not found at {path}, using defaults")
        raw = {}
    else:
        with open(path, "r", encoding="utf-8") as f:
            raw = yaml.safe_load(f) or {}

    cfg = Config()

    # --- Search ---
    s = raw.get("search", {})
    cfg.search = SearchConfig(
        roles=s.get("roles", cfg.search.roles),
        locations=s.get("locations", cfg.search.locations),
        pages_per_role=s.get("pages_per_role", cfg.search.pages_per_role),
        delay_between_searches=s.get("delay_between_searches", cfg.search.delay_between_searches),
        scrape_full_description=s.get("scrape_full_description", cfg.search.scrape_full_description),
        max_description_scrapes=s.get("max_description_scrapes", cfg.search.max_description_scrapes),
    )

    # --- Filter ---
    f = raw.get("filter", {})
    cfg.filter = FilterConfig(
        max_days_old=f.get("max_days_old", cfg.filter.max_days_old),
        top_n=f.get("top_n", cfg.filter.top_n),
        data_role_keywords=f.get("data_role_keywords", cfg.filter.data_role_keywords),
        skill_weights=f.get("skill_weights", cfg.filter.skill_weights),
        seniority_penalty_keywords=f.get("seniority_penalty_keywords", cfg.filter.seniority_penalty_keywords),
        exclude_keywords=f.get("exclude_keywords", cfg.filter.exclude_keywords),
        weight_skill=f.get("weight_skill", cfg.filter.weight_skill),
        weight_recency=f.get("weight_recency", cfg.filter.weight_recency),
        weight_experience=f.get("weight_experience", cfg.filter.weight_experience),
        weight_freshness=f.get("weight_freshness", cfg.filter.weight_freshness),
    )

    # --- Apply ---
    a = raw.get("apply", {})
    cfg.apply = ApplyConfig(
        batch_size=a.get("batch_size", cfg.apply.batch_size),
        delay_between_jobs=a.get("delay_between_jobs", cfg.apply.delay_between_jobs),
        delay_between_batches=a.get("delay_between_batches", cfg.apply.delay_between_batches),
        screenshot_on_failure=a.get("screenshot_on_failure", cfg.apply.screenshot_on_failure),
        max_chatbot_turns=a.get("max_chatbot_turns", cfg.apply.max_chatbot_turns),
    )

    # --- Browser ---
    b = raw.get("browser", {})
    cfg.browser = BrowserConfig(
        profile_dir=b.get("profile_dir", cfg.browser.profile_dir),
        headless=b.get("headless", cfg.browser.headless),
        viewport_width=b.get("viewport_width", cfg.browser.viewport_width),
        viewport_height=b.get("viewport_height", cfg.browser.viewport_height),
    )

    # --- Paths ---
    p = raw.get("paths", {})
    cfg.paths = PathsConfig(
        scraped_jobs=p.get("scraped_jobs", cfg.paths.scraped_jobs),
        top_jobs=p.get("top_jobs", cfg.paths.top_jobs),
        applied_history=p.get("applied_history", cfg.paths.applied_history),
        log_file=p.get("log_file", cfg.paths.log_file),
        progress_csv=p.get("progress_csv", cfg.paths.progress_csv),
        checkpoint_file=p.get("checkpoint_file", cfg.paths.checkpoint_file),
        screenshot_dir=p.get("screenshot_dir", cfg.paths.screenshot_dir),
    )

    # --- Profile ---
    prof = raw.get("profile", {})
    cfg.profile = ProfileConfig(
        gender=prof.get("gender", cfg.profile.gender),
        current_ctc_lacs=str(prof.get("current_ctc_lacs", cfg.profile.current_ctc_lacs)),
        expected_ctc_lacs=str(prof.get("expected_ctc_lacs", cfg.profile.expected_ctc_lacs)),
        notice_period_days=str(prof.get("notice_period_days", cfg.profile.notice_period_days)),
        notice_period_text=str(prof.get("notice_period_text", cfg.profile.notice_period_text)),
        experience_years=str(prof.get("experience_years", cfg.profile.experience_years)),
        default_yes_no=prof.get("default_yes_no", cfg.profile.default_yes_no),
        structured_profile=prof.get("structured_profile", {}),
        candidate_skills=[
            str(s).lower().strip()
            for s in prof.get("candidate_skills", cfg.profile.candidate_skills)
        ],
        cover_letter_note=str(prof.get("cover_letter_note", cfg.profile.cover_letter_note)),
    )

    # --- LLM Settings ---
    llm_raw = raw.get("llm", {})
    provider = llm_raw.get("provider", cfg.llm.provider)
    # For Ollama, no API key is needed — we use the string "ollama" as a sentinel.
    if provider.lower() == "ollama":
        api_key = "ollama"
    else:
        api_key = (
            os.getenv("OPENROUTER_API_KEY")
            or os.getenv("OPENAI_API_KEY")
            or os.getenv("GROQ_API_KEY")
            or llm_raw.get("api_key", "")
        )
    cfg.llm = LLMConfig(
        enabled=llm_raw.get("enabled", cfg.llm.enabled),
        provider=provider,
        model=llm_raw.get("model", cfg.llm.model),
        temperature=float(llm_raw.get("temperature", cfg.llm.temperature)),
        api_key=api_key,
    )

    # --- Credentials ---
    cfg.naukri_email = os.getenv("NAUKRI_EMAIL", "")
    cfg.naukri_password = os.getenv("NAUKRI_PASSWORD", "")

    # --- Validation ---
    _validate_config(cfg)

    return cfg


def _validate_config(cfg: Config) -> None:
    """Validate config values and print warnings for invalid settings."""
    warnings = []

    if cfg.apply.batch_size < 1:
        warnings.append(f"apply.batch_size must be >= 1 (got {cfg.apply.batch_size})")
        cfg.apply.batch_size = 10

    if cfg.apply.delay_between_jobs < 0:
        warnings.append(f"apply.delay_between_jobs must be >= 0 (got {cfg.apply.delay_between_jobs})")
        cfg.apply.delay_between_jobs = 5

    if cfg.filter.top_n < 1:
        warnings.append(f"filter.top_n must be >= 1 (got {cfg.filter.top_n})")
        cfg.filter.top_n = 50

    if cfg.search.pages_per_role < 1:
        warnings.append(f"search.pages_per_role must be >= 1 (got {cfg.search.pages_per_role})")
        cfg.search.pages_per_role = 3

    weight_sum = (cfg.filter.weight_skill + cfg.filter.weight_recency
                  + cfg.filter.weight_experience + cfg.filter.weight_freshness)
    if abs(weight_sum - 1.0) > 0.01:
        warnings.append(
            f"Scoring weights should sum to 1.0 (got {weight_sum:.2f}): "
            f"skill={cfg.filter.weight_skill}, recency={cfg.filter.weight_recency}, "
            f"experience={cfg.filter.weight_experience}, freshness={cfg.filter.weight_freshness}"
        )

    for w in warnings:
        print(f"⚠️  Config warning: {w}")


# Module-level singleton for convenience
_config: Config = None


def get_config() -> Config:
    """Return cached config singleton, loading on first call."""
    global _config
    if _config is None:
        _config = load_config()
    return _config


def reset_config() -> None:
    """Clear the cached config singleton (useful for tests)."""
    global _config
    _config = None
