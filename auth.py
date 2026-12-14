"""
Shared authentication module for Naukri.

Provides a single login_to_naukri() function used by both the scraper
and the applicant, eliminating the duplicate implementations.
"""

import sys
import time


from utils import init_utf8, apply_stealth, log, SESSION_INDICATORS

init_utf8()


def safe_input(prompt: str = "", raise_on_noninteractive: bool = False) -> str:
    """Like input() but raises RuntimeError when stdin is not a terminal."""
    if sys.stdin and sys.stdin.isatty():
        return input(prompt)
    else:
        # Running non-interactively
        if raise_on_noninteractive:
            raise RuntimeError(
                f"{prompt.strip()} — Running non-interactively and cannot prompt the user. "
                "Check credentials in .env or the browser profile session."
            )
        print(prompt)
        print("   (Non-interactive mode — auto-continuing in 5s...)")
        time.sleep(5)
        return ""


def login_to_naukri(page, email: str = "", password: str = "",
                    log_file: str = None) -> bool:
    """
    Log into Naukri using the persistent browser profile.

    Strategy:
      1. Navigate to naukri.com
      2. Check if already logged in (session from profile dir)
      3. If not, attempt auto-login with credentials
      4. If auto-login fails, prompt user for manual login

    Parameters
    ----------
    page : playwright.sync_api.Page
    email : str
        Naukri email/username.
    password : str
        Naukri password.
    log_file : str, optional
        Path to append log messages to.

    Returns
    -------
    bool
        True if login succeeded (or was already active).
    """
    log("🔐 Checking Naukri login status...", log_file)

    try:
        page.goto("https://www.naukri.com/", wait_until="domcontentloaded",
                   timeout=30000)
        # Give the page a moment to settle and render login/profile elements
        page.wait_for_timeout(3000)
    except Exception as e:
        log(f"⚠️  Could not load naukri.com: {e}", log_file)
        log("Please check your internet connection.", log_file)
        return False

    # --- Check if already logged in ---
    # Uses SESSION_INDICATORS from utils (single source of truth)
    already_logged_in = False
    for selector in SESSION_INDICATORS:
        try:
            if page.locator(selector).first.is_visible(timeout=2000):
                already_logged_in = True
                break
        except Exception:
            continue

    if already_logged_in:
        log("✓ Existing Naukri session found — already logged in", log_file)
        return True

    # --- Need to log in ---
    if not email or not password or email == "your_email@example.com":
        log("⚠️  No credentials in .env — manual login required", log_file)
        safe_input(
            "   Please log in manually in the browser, then press ENTER...",
            raise_on_noninteractive=True,
        )
        return True

    log("  Attempting automatic login...", log_file)

    try:
        # Find and click the login button/link
        login_clicked = False
        login_selectors = [
            "a:has-text('Login')",
            "a:has-text('Log in')",
            "button:has-text('Login')",
            "button:has-text('Log in')",
        ]
        for sel in login_selectors:
            try:
                el = page.locator(sel).first
                if el.is_visible(timeout=2000):
                    el.click()
                    login_clicked = True
                    break
            except Exception:
                continue

        if not login_clicked:
            log("⚠️  Could not find login button — manual login required",
                log_file)
            safe_input(
                "   Please log in manually, then press ENTER...",
                raise_on_noninteractive=True,
            )
            return True

        page.wait_for_load_state("domcontentloaded", timeout=10000)
        page.wait_for_timeout(2000)

        # Fill email
        email_selectors = [
            "input[type='text'][placeholder*='email']",
            "input[type='email']",
            "input#usernameField",
            "input[placeholder*='Email']",
        ]
        email_filled = False
        for sel in email_selectors:
            try:
                el = page.locator(sel).first
                if el.is_visible(timeout=2000):
                    el.fill(email)
                    email_filled = True
                    break
            except Exception:
                continue

        if not email_filled:
            log("⚠️  Could not find email field — manual login required",
                log_file)
            safe_input(
                "   Please log in manually, then press ENTER...",
                raise_on_noninteractive=True,
            )
            return True

        page.wait_for_timeout(500)

        # Fill password
        try:
            page.locator("input[type='password']").first.fill(password)
        except Exception:
            log("⚠️  Could not find password field — manual login required",
                log_file)
            safe_input(
                "   Please log in manually, then press ENTER...",
                raise_on_noninteractive=True,
            )
            return True

        page.wait_for_timeout(500)

        # Click submit
        submit_selectors = [
            "button:has-text('Login')",
            "button:has-text('Sign In')",
            "button[type='submit']",
        ]
        for sel in submit_selectors:
            try:
                el = page.locator(sel).first
                if el.is_visible(timeout=2000):
                    el.click()
                    break
            except Exception:
                continue

        # Wait for login to complete
        page.wait_for_load_state("domcontentloaded", timeout=30000)
        page.wait_for_timeout(3000)

        # Verify login succeeded
        for selector in SESSION_INDICATORS:
            try:
                if page.locator(selector).first.is_visible(timeout=3000):
                    log("✓ Successfully logged in to Naukri", log_file)
                    return True
            except Exception:
                continue

        # Could not verify — ask user
        log("⚠️  Login may have failed (CAPTCHA/OTP?) — please verify",
            log_file)
        safe_input(
            "   Complete any verification in the browser, then press ENTER...",
            raise_on_noninteractive=False,  # Allow waiting here (CAPTCHA is expected)
        )
        return True

    except Exception as e:
        log(f"⚠️  Auto-login failed: {e}", log_file)
        safe_input(
            "   Please log in manually in the browser, then press ENTER...",
            raise_on_noninteractive=True,
        )
        return True
