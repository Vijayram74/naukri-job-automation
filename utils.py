"""
Shared utilities for Naukri Automation.

Provides common functions used across multiple modules:
  - UTF-8 output initialization (Windows)
  - Unified logging
  - URL slug builder
  - Common CSS selector constants
"""

import os
import re
import sys
from datetime import datetime


# ── UTF-8 Output (Windows) ───────────────────────────────────────────────

def init_utf8():
    """Configure UTF-8 output on Windows to handle emojis/unicode."""
    if sys.platform == "win32":
        os.environ.setdefault("PYTHONIOENCODING", "utf-8")
        if hasattr(sys.stdout, "reconfigure"):
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        if hasattr(sys.stderr, "reconfigure"):
            sys.stderr.reconfigure(encoding="utf-8", errors="replace")


# ── Logging ──────────────────────────────────────────────────────────────

_LOG_MAX_BYTES = 5 * 1024 * 1024  # 5 MB — rotate when exceeded


def _rotate_log_if_needed(log_file: str) -> None:
    """Rename log_file to log_YYYYMMDD_HHMMSS.txt when it exceeds _LOG_MAX_BYTES."""
    if not os.path.exists(log_file):
        return
    if os.path.getsize(log_file) < _LOG_MAX_BYTES:
        return
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    base, ext = os.path.splitext(log_file)
    archive = f"{base}_{ts}{ext}"
    try:
        os.rename(log_file, archive)
    except OSError:
        pass  # If rename fails, keep writing to existing file


def log(message: str, log_file: str = None) -> None:
    """Print and optionally write to log file (auto-rotates at 5 MB)."""
    timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    formatted = f"[{timestamp}] {message}"
    try:
        print(formatted)
    except UnicodeEncodeError:
        print(formatted.encode("ascii", "replace").decode("ascii"))
    if log_file:
        os.makedirs(os.path.dirname(log_file) or ".", exist_ok=True)
        _rotate_log_if_needed(log_file)
        with open(log_file, "a", encoding="utf-8") as f:
            f.write(formatted + "\n")


# ── URL Slug ─────────────────────────────────────────────────────────────

def build_slug(text: str) -> str:
    """Convert a role or location string to a Naukri-compatible URL slug.

    Examples:
        'Data Analyst'  -> 'data-analyst'
        'AI/ML Engineer' -> 'ai-ml-engineer'
        'Junior Data Analyst' -> 'junior-data-analyst'
    """
    slug = text.lower().strip()
    slug = re.sub(r"[^a-z0-9]+", "-", slug)
    return slug.strip("-")


# ── Common CSS Selectors ─────────────────────────────────────────────────

# Success confirmation selectors after applying (including Naukri Campus upsell)
SUCCESS_SELECTORS = [
    "text='You have successfully applied'",
    "div:has-text('You have successfully applied')",
    "span:has-text('You have successfully applied')",
    "text='Applied Successfully'",
    "text='Application Submitted'",
    "text='You have already applied'",
    "text='Application Sent'",
    "div:has-text('Applied Successfully')",
    "div:has-text('Application Submitted')",
    "div:has-text('Application sent successfully')",
    "button:has-text('Applied')",
    "button[class*='applied']",
    "text='Boost your interview preparation with AI'",
    "text='For which role do you want to prepare for the interview?'",
    "div:has-text('Boost your interview preparation')",
    "div:has-text('interview preparation with AI')",
    "button:has-text('Customise preparation')",
]

# Expired job indicators
EXPIRED_SELECTORS = [
    "text='Job you are looking for is expired'",
    "div:has-text('Job you are looking for is expired')",
    "div:has-text('is expired. There are similar jobs below')",
    "text='This job is no longer available'",
]

# Already-applied indicators (scoped to avoid false positives on badge/filter text)
ALREADY_APPLIED_SELECTORS = [
    "text='Already Applied'",
    "button:has-text('Already Applied')",
    "button:has-text('Applied')",
    "button[class*='already-applied']",
    "div.already-applied",
    "span:has-text('Already Applied')",
    "div[class*='apply-message']:has-text('Applied')",
]

# Chatbot drawer visibility selectors
CHATBOT_DRAWER_SELECTORS = [
    "div._chatBotContainer",
    "div.chatbot_Drawer",
    "div[class*='chatbot']:not(.nI-gNb-drawer)",
    "div[class*='chat-container']",
    "div[class*='drawer']:not(.nI-gNb-drawer)",
    "div.apply-message-container",
]

# Apply button selectors — ordered from most specific to most generic.
# "Apply on company site" links are intentionally placed LAST so the direct
# apply button is always preferred over the external redirect link.
APPLY_BUTTON_SELECTORS = [
    "button#apply-button",
    "button.styles_apply-button__N2dDg",
    "button[class*='apply-button']",
    "button:has-text('Apply Now')",
    "button:has-text('APPLY NOW')",
    "button:has-text('Apply'):not(:has-text('company site')):not(:has-text('Company Site'))",
    "button:has-text('APPLY'):not(:has-text('company site'))",
    "div[class*='apply'] button:not(:has-text('company site'))",
    "button[class*='apply']:not(:has-text('company site'))",
    # External / company-site links — checked last (will be flagged as external_redirect)
    "a:has-text('Apply on company site')",
    "a:has-text('Apply on Company Site')",
    "a:has-text('Apply')",
]

# Login session indicators — checked to confirm user is logged in.
# Naukri updates its nav markup frequently; keep this list broad.
SESSION_INDICATORS = [
    "a:has-text('View profile')",
    "div[class*='nI-gNb-drawer']",
    "a[href*='mnjuser/profile']",
    "span[class*='nI-gNb-sb__uN']",
    # Newer nav variants
    "a[href*='/mnjuser/']",
    "div[class*='user-name']",
    "span[class*='user-name']",
    "button[class*='profile']",
    "div[class*='nI-gNb-menu']:has-text('Profile')",
]


# ── Stealth & Anti-Detection Settings ────────────────────────────────────

STEALTH_BROWSER_ARGS = [
    "--disable-blink-features=AutomationControlled",
    "--no-sandbox",
    "--disable-infobars",
    "--disable-dev-shm-usage",
]

STEALTH_IGNORE_DEFAULT_ARGS = [
    "--enable-automation",
]


def apply_stealth(page_or_context) -> None:
    """Mask common automation fingerprints on page or browser context."""
    stealth_script = """
    // Hide webdriver flag
    Object.defineProperty(navigator, 'webdriver', { get: () => undefined });
    // Spoof chrome runtime
    window.chrome = window.chrome || { runtime: {} };
    // Spoof plugin list (empty list is a bot signal)
    Object.defineProperty(navigator, 'plugins', {
        get: () => [1, 2, 3, 4, 5],
    });
    // Spoof language
    Object.defineProperty(navigator, 'languages', {
        get: () => ['en-IN', 'en-US', 'en'],
    });
    """
    try:
        page_or_context.add_init_script(stealth_script)
    except Exception:
        pass

