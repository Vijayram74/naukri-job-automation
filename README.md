# Naukri Job Automation

Automatically scrape, filter, rank, and apply to **data-role** jobs on Naukri.com.

Focuses on: Data Analyst, Business Analyst, Data Scientist, Data Engineer, BI Analyst, ML/AI roles, and similar data-related positions.

## Quick Start

```powershell
# 1. Activate virtual environment
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
playwright install chromium

# 2. Set your credentials
# Edit .env and add your NAUKRI_EMAIL and NAUKRI_PASSWORD

# 3. Configure (optional)
# Edit config.yaml to customize roles, candidate skills, LLM, or review settings

# 4. Run the recommended exhaustive pipeline
python naukri.py pipeline
```

## CLI Commands

| Command | Description |
|---------|-------------|
| `python naukri.py pipeline` | **(Recommended)** Exhaustive role-by-role pipeline with Human Review Gate |
| `python naukri.py pipeline --dry-run` | Preview applications without clicking Apply |
| `python naukri.py pipeline --resume` | Resume from last completed role |
| `python naukri.py pipeline --auto-approve` | Bypass human review gate (unattended mode) |
| `python naukri.py scrape` | Collect job listings from Naukri (with pagination) |
| `python naukri.py filter` | Filter & rank — keep only data-role jobs, score top 50 |
| `python naukri.py apply` | Apply to top jobs in batches |
| `python naukri.py status` | Show pipeline, checkpoint, and history status |

## Pipeline Architecture

```
SLOT 1: SEARCHING → SCRAPING → DEDUPLICATING → FILTERING → RANKING → TOP 50 → APPLYING → COMPLETED
                                                                                      ↓
SLOT 2: (new batch, starts only after Slot 1 completes)
```

Each batch:
1. Scrapes jobs across Tier 1 & Tier 2 data roles × 3 pages
2. Deduplicates by company+title
3. Filters to data-role titles only
4. Scores with weighted formula (skills + recency + experience + freshness)
5. Shortlists top 50
6. Applies with chatbot auto-answering and crash recovery

## Configuration

All settings are in `config.yaml` — no need to edit Python code:

- **Search:** Job roles (Tier 1 & Tier 2 + variations), locations, pages per role
- **Filter:** Data-role keywords, skill weights, seniority penalties
- **Scoring:** 4-factor weighted formula (skills 50%, recency 25%, experience 15%, freshness 10%)
- **Apply:** Batch size (10), delays (5s between jobs, 2min between batches), configurable chatbot turns
- **Browser:** Profile directory, headless mode, viewport size
- **Paths:** CSV/log file locations

Credentials go in `.env`:

```text
NAUKRI_EMAIL=your_email@example.com
NAUKRI_PASSWORD=your_password
```

## Workflow

```
scrape → filter (weighted scoring + deduplicate history) → apply (auto-answers chatbot questions)
  │         │                                                   │
  │         │                                                   ├── Multi-signal submission verification
  │         │                                                   ├── Automatic chatbot screening answers
  │         │                                                   ├── Persistent applied history (prevents duplicates)
  │         │                                                   └── Checkpoint saved after each job (crash-safe)
  │         │
  │         ├── 4-factor weighted scoring (skills + recency + experience + freshness)
  │         ├── Excludes previously applied jobs from shortlist
  │         ├── Data-role gate (drops non-data titles)
  │         ├── Experience hard gate (drops >5yr requirement)
  │         └── Selects Top 50 jobs
  │
  ├── Multi-page pagination (3 pages per role)
  ├── Tier 1 & Tier 2 data roles (Analyst, Scientist, Engineer, BI, MIS)
  └── Deduplication
```

## Files

| File | Purpose |
|------|---------|
| `naukri.py` | Unified CLI entry point |
| `role_pipeline.py` | Exhaustive role-by-role orchestrator with review gate |
| `review.py` | Interactive Human Review Gate (HTML dashboard & server) |
| `config.yaml` | All user-configurable settings, candidate skills & profile |
| `config.py` | Centralized config loader & validator |
| `llm_answerer.py` | AI fallback for chatbot questions (Ollama local / Cloud) |
| `naukri_automation.py` | Scraper with card tag extraction & full JD enrichment |
| `filter_top_jobs.py` | 4-factor scoring, missing skills, and Skill Gap report |
| `apply_to_jobs.py` | Application engine with chatbot handler & safety checks |
| `save_external_jobs.py`| Saves non-Naukri external redirect listings to HTML/CSV |
| `history.py` | Persistent cross-run applied jobs registry |
| `checkpoint.py` | Crash-recovery checkpoint system |
| `tests/` | Comprehensive test suite (23 unit tests) |
| `data/review_queue/` | Interactive review dashboards for approved submissions |
| `data/external_jobs/` | Extracted external company links and reports |
| `logs/` | Application logs, checkpoints, screenshots |

## Running Tests

Run the full automated test suite anytime:

```bash
pytest tests/ -v
```

## Human Review Gate

Before any application is clicked, the pipeline generates a sleek review dashboard in `data/review_queue/` and opens it in your browser:
- Inspect matched skills (`✓ Python`, `✓ SQL`) vs missing skills (`⚠ Tableau`).
- Toggle individual jobs or use quick buttons: **Top 10**, **All**, **None**.
- Real-time search filter for companies and titles.
- Click **Approve & Submit** to submit chosen jobs, or approve directly from the terminal prompt.
- Bypass via `--auto-approve` for scheduled/unattended automation.

## AI / LLM Fallback (Local & Cloud)

`naukri-automation` uses deterministic heuristics first. For complex, open-ended screening questions, it consults your configured LLM:

- **Local Ollama (Default & Recommended)**: Completely private, free, and runs on your machine.
  ```bash
  # 1. Install Ollama: https://ollama.com
  # 2. Pull model:
  ollama pull qwen2.5:14b
  # 3. Start Ollama:
  ollama serve
  ```
  In `config.yaml`: `provider: "ollama"`, `model: "qwen2.5:14b"`. No API key needed!
- **Cloud Providers**: OpenRouter, OpenAI, or Groq (set API keys in `.env`).

## Safety & Stealth

- **Anti-bot Hardening**: Includes `--disable-blink-features=AutomationControlled`, `--disable-infobars`, and `navigator.webdriver` masking.
- **Human-like Delays**: Applications are spaced in configurable batches with jitter.
- **Smart Detection**: Detects expired postings and Naukri Campus post-apply confirmation screens.
- **Checkpoint Crash Recovery**: Saves after every single job — resume on crash with `--resume`.
- **Dry-run mode** lets you preview everything without clicking Apply.

## Application Outcomes

| Status | Meaning |
|--------|---------|
| ✓ `applied` | Success message confirmed (including post-apply upsell screens) |
| ⚠ `already_applied` | Previously applied — skipped |
| ⏰ `expired` | Job posting expired on Naukri |
| 🔗 `external_redirect` | Opens company site — not auto-applied |
| 📝 `needs_review` | Multi-step form detected (questionnaire/upload) |
| ❓ `uncertain` | Could not confirm outcome — check manually |
| ✗ `failed` | Error or button not found |

