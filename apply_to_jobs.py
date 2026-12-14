"""
Naukri job application engine with chatbot questionnaire handling and history tracking.

Key capabilities:
  - Multi-signal verification: confirms actual submission
  - Interactive Naukri chatbot/drawer screening question handling
  - Persistent applied-history integration: prevents applying to duplicates
  - Checkpoint after every job: crash-safe resume
  - Screenshot on failure/uncertain: for debug visibility
  - Dry-run mode: preview without clicking Apply
  - Shared auth: single login implementation
"""

import os
import sys
import time
import random
from datetime import datetime

import pandas as pd
from playwright.sync_api import sync_playwright

from auth import login_to_naukri
from checkpoint import (
    archive_checkpoint,
    create_checkpoint,
    get_pending_jobs,
    get_summary,
    load_checkpoint,
    update_job_status,
)
from config import get_config
from history import is_already_applied, record_applied_job

from utils import (
    init_utf8,
    log as log_message,
    STEALTH_BROWSER_ARGS,
    STEALTH_IGNORE_DEFAULT_ARGS,
    apply_stealth,
    SUCCESS_SELECTORS,
    EXPIRED_SELECTORS,
    ALREADY_APPLIED_SELECTORS,
    APPLY_BUTTON_SELECTORS,
    CHATBOT_DRAWER_SELECTORS,
)
from llm_answerer import answer_screening_question

init_utf8()


def _jitter(seconds: float, pct: float = 0.20) -> float:
    """Return `seconds` ± up to `pct` fraction of randomized jitter."""
    delta = seconds * pct
    return seconds + random.uniform(-delta, delta)


# log_message is imported from utils.log above


# ── Screenshot helper ─────────────────────────────────────────────────────


def take_screenshot(page, screenshot_dir: str, label: str) -> str:
    """Save a screenshot and return the file path."""
    os.makedirs(screenshot_dir, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    safe_label = "".join(c if c.isalnum() or c in "-_ " else "_" for c in label)[:50]
    path = os.path.join(screenshot_dir, f"{ts}_{safe_label}.png")
    try:
        page.screenshot(path=path, full_page=False)
    except Exception:
        return ""
    return path


# ── Chatbot Screening Questionnaire Handler ──────────────────────────────


# ── Chatbot helpers ───────────────────────────────────────────────────────

_SAVE_BTN_SEL = (
    "div.sendMsg, .sendMsg, [class*='sendMsg'], "
    "button:has-text('Save'), button:has-text('Submit'), "
    "button:has-text('Save and Apply'), button:has-text('Save & Apply')"
)
_NEXT_QUESTION_SEL = (
    "label.ssrc__label, div.ssrc__radio-btn-container, "
    "div.singleselect-radiobutton label, .chatbot_Chip, "
    "div[class*='Chip'], div.textArea[contenteditable='true'], "
    ".botItem, div.sendMsg"
)


def _click_save_button(page, log_file: str = None) -> bool:
    """Click the chatbot Save/Submit button. Returns True if clicked."""
    btns = page.locator(_SAVE_BTN_SEL)
    for i in range(btns.count()):
        btn = btns.nth(i)
        try:
            if btn.is_visible(timeout=300):
                btn.click(force=True, timeout=2000)
                log_message("      ✓ Clicked 'Save / Submit'", log_file)
                return True
        except Exception:
            continue
    # JS fallback
    try:
        page.evaluate("() => { const b = document.querySelector('.sendMsg'); if (b) b.click(); }")
        log_message("      ✓ Triggered Save via JS fallback", log_file)
        return True
    except Exception:
        return False


def handle_chatbot_questionnaire(page, config, log_file: str = None) -> bool:
    """
    Interactively answer Naukri chatbot screening questions and submit.

    Handles:
      - Career break questions -> "No"
      - Resume upload questions -> "I'll do it later"
      - Experience questions -> "I am Fresher", "0", "06 months", lowest chip, or numeric 0
      - CTC questions -> "Skip this question" or valid numeric format
      - Yes/No questions -> "Yes"
      - Gender selection -> "Male"
      - Notice period -> "15 Days" / "Immediate"
      - Contenteditable text areas (div.textArea) and Save button (div.sendMsg)
    """
    prof = config.profile
    log_message("    🤖 Handling Naukri chatbot screening questions...", log_file)

    success_selectors = SUCCESS_SELECTORS
    max_turns = getattr(config.apply, "max_chatbot_turns", 20)

    for turn in range(1, max_turns + 1):
        # Wait for next question to appear (event-driven, not blind sleep)
        try:
            page.wait_for_selector(_NEXT_QUESTION_SEL, timeout=2500)
        except Exception:
            pass

        # 1. Check if application already confirmed inside chatbot or page
        for sel in success_selectors:
            try:
                if page.locator(sel).first.is_visible(timeout=500):
                    log_message("      ✓ Success confirmation detected!", log_file)
                    return True
            except Exception:
                continue

        # 2. Check if chatbot drawer is still visible (exclude navbar drawer nI-gNb-drawer)
        drawer_visible = False
        for d_sel in CHATBOT_DRAWER_SELECTORS:
            try:
                el = page.locator(d_sel).first
                if el.is_visible(timeout=500):
                    drawer_visible = True
                    break
            except Exception:
                continue

        if not drawer_visible and turn > 1:
            log_message("      ✓ Chatbot drawer closed — application submitted", log_file)
            return True

        # 3. Read the latest bot message text to understand the question
        last_bot_text = ""
        try:
            bot_msgs = page.locator(".botItem, div.botMsg, div[class*='botItem'], div[class*='msg']")
            count = bot_msgs.count()
            for b_idx in range(count):
                txt = bot_msgs.nth(b_idx).inner_text(timeout=300).strip().lower()
                if txt:
                    last_bot_text = txt
        except Exception:
            pass

        answered = False

        # 4. Check for radio options (e.g. singleselect-radiobutton, label.ssrc__label, Yes/No)
        radios = page.locator("label.ssrc__label, div.ssrc__radio-btn-container, div.singleselect-radiobutton label, input[type='radio']")
        if radios.count() > 0:
            radio_items = []
            for r_i in range(radios.count()):
                r = radios.nth(r_i)
                try:
                    if r.is_visible(timeout=200):
                        t = r.inner_text(timeout=200).strip()
                        if t:
                            radio_items.append((r, t))
                except Exception:
                    pass

            if radio_items:
                r_texts = [item[1] for item in radio_items]
                r_texts_lower = [t.lower() for t in r_texts]
                target_radio = None
                desc = ""

                # If Yes/No
                if "yes" in r_texts_lower and "no" in r_texts_lower:
                    if "break" in last_bot_text:
                        chosen = "no"
                    else:
                        chosen = prof.default_yes_no.lower()
                    idx = r_texts_lower.index(chosen) if chosen in r_texts_lower else 0
                    target_radio = radio_items[idx][0]
                    desc = f"Selected radio option '{r_texts[idx]}'"
                elif any("skip" in t for t in r_texts_lower):
                    idx = next(i for i, t in enumerate(r_texts_lower) if "skip" in t)
                    target_radio = radio_items[idx][0]
                    desc = f"Selected radio '{r_texts[idx]}'"
                else:
                    llm_choice = answer_screening_question(
                        last_bot_text, r_texts, input_type="options",
                        profile=prof, llm_config=getattr(config, "llm", None),
                    )
                    if llm_choice and llm_choice in r_texts:
                        idx = r_texts.index(llm_choice)
                        target_radio = radio_items[idx][0]
                        desc = f"Selected AI-chosen radio option '{r_texts[idx]}'"
                    else:
                        target_radio = radio_items[0][0]
                        desc = f"Selected first radio option '{r_texts[0]}'"

                if target_radio:
                    try:
                        try:
                            target_radio.click(force=True, timeout=2000)
                        except Exception:
                            pass
                        try:
                            chosen_val = "No" if "no" in desc.lower() else "Yes"
                            page.evaluate("""(val) => {
                                const inp = document.querySelector(`input[type="radio"][value="${val}"]`) ||
                                            document.querySelector(`input[type="radio"]#${val}`);
                                if (inp) {
                                    inp.click();
                                    inp.checked = true;
                                    inp.dispatchEvent(new Event('change', { bubbles: true }));
                                    inp.dispatchEvent(new Event('input', { bubbles: true }));
                                }
                            }""", chosen_val)
                        except Exception:
                            pass
                        log_message(f"      ✓ {desc}", log_file)
                        page.wait_for_timeout(600)
                        _click_save_button(page, log_file)
                        answered = True
                        page.wait_for_timeout(800)
                    except Exception as e:
                        log_message(f"      ✗ Error clicking radio: {e}", log_file)

        # 5. Check for clickable chips / options (.chatbot_Chip, [class*='chip'], buttons)
        if not answered:
            chips = page.locator(".chatbot_Chip, div[class*='Chip'], [class*='chipItem'], [class*='chipInRow'], .chipItem, div.chipMsg")
            visible_chips = []
            for i in range(chips.count()):
                ch = chips.nth(i)
                try:
                    if ch.is_visible(timeout=200):
                        txt = ch.inner_text(timeout=200).strip()
                        if txt:
                            visible_chips.append((ch, txt))
                except Exception:
                    pass

            if visible_chips:
                chip_texts = [item[1] for item in visible_chips]
                chip_texts_lower = [t.lower() for t in chip_texts]

                target_chip = None
                action_desc = ""

                # 5a. CTC question with "Skip" chip or "invalid" warning:
                if any(k in last_bot_text for k in ["ctc", "salary", "invalid", "lacs", "lakh"]) and any("skip" in t for t in chip_texts_lower):
                    idx = next(i for i, t in enumerate(chip_texts_lower) if "skip" in t)
                    target_chip = visible_chips[idx][0]
                    action_desc = f"Selected '{chip_texts[idx]}' (skipped CTC)"

                # 5b. Resume upload: "Please upload your resume" -> "I'll do it later"
                elif any("later" in t or "do it later" in t for t in chip_texts_lower):
                    idx = next(i for i, t in enumerate(chip_texts_lower) if "later" in t)
                    target_chip = visible_chips[idx][0]
                    action_desc = f"Selected '{chip_texts[idx]}' (resume later)"

                # 5c. Career break: "Are you on a career break?" -> "No"
                elif "break" in last_bot_text and "no" in chip_texts_lower:
                    idx = chip_texts_lower.index("no")
                    target_chip = visible_chips[idx][0]
                    action_desc = "Selected 'No' (career break)"

                # 5d. Experience questions (e.g. "How many years of experience..."):
                elif any(k in last_bot_text for k in ["experience", "years", "month"]):
                    fresher_matches = ["fresher", "i am fresher", "0", "0-1", "0 to 1", "06 month", "6 to 12 month", "less than 1", "1 year"]
                    matched_idx = None
                    for fm in fresher_matches:
                        for i, t in enumerate(chip_texts_lower):
                            if fm in t:
                                matched_idx = i
                                break
                        if matched_idx is not None:
                            break
                    if matched_idx is not None:
                        target_chip = visible_chips[matched_idx][0]
                        action_desc = f"Selected experience: '{chip_texts[matched_idx]}'"
                    else:
                        target_chip = visible_chips[0][0]
                        action_desc = f"Selected experience option: '{chip_texts[0]}'"

                # 5e. Yes/No questions:
                elif "yes" in chip_texts_lower and "no" in chip_texts_lower:
                    chosen = prof.default_yes_no.lower()
                    idx = chip_texts_lower.index(chosen) if chosen in chip_texts_lower else 0
                    target_chip = visible_chips[idx][0]
                    action_desc = f"Selected '{chip_texts[idx]}'"

                # 5f. Gender questions:
                elif "gender" in last_bot_text or any(g in chip_texts_lower for g in ["male", "female"]):
                    g_target = prof.gender.lower()
                    idx = next((i for i, t in enumerate(chip_texts_lower) if g_target in t), 0)
                    target_chip = visible_chips[idx][0]
                    action_desc = f"Selected Gender: '{chip_texts[idx]}'"

                # 5g. Notice period questions:
                elif "notice" in last_bot_text:
                    notice_targets = ["immediate", "15 days", "serving notice", "30 days", "15"]
                    idx = next((i for i, t in enumerate(chip_texts_lower) if any(nt in t for nt in notice_targets)), 0)
                    target_chip = visible_chips[idx][0]
                    action_desc = f"Selected Notice: '{chip_texts[idx]}'"

                # 5h. General fallback: if "Skip" is an option, click it; otherwise try LLM fallback or pick first option
                else:
                    if any("skip" in t for t in chip_texts_lower):
                        idx = next(i for i, t in enumerate(chip_texts_lower) if "skip" in t)
                        target_chip = visible_chips[idx][0]
                        action_desc = f"Selected '{chip_texts[idx]}'"
                    else:
                        llm_choice = answer_screening_question(
                            last_bot_text, chip_texts, input_type="options",
                            profile=prof, llm_config=getattr(config, "llm", None),
                        )
                        if llm_choice and llm_choice in chip_texts:
                            idx = chip_texts.index(llm_choice)
                            target_chip = visible_chips[idx][0]
                            action_desc = f"Selected AI-chosen option: '{chip_texts[idx]}'"
                        else:
                            target_chip = visible_chips[0][0]
                            action_desc = f"Selected option: '{chip_texts[0]}'"

                if target_chip:
                    try:
                        target_chip.click()
                        log_message(f"      ✓ {action_desc}", log_file)
                        answered = True
                        page.wait_for_timeout(800)
                    except Exception as e:
                        log_message(f"      ✗ Error clicking chip: {e}", log_file)

        # 6. Check for text input (div.textArea[contenteditable='true'], input, etc.)
        if not answered:
            text_inputs = page.locator(
                "div.textArea[contenteditable='true'], [contenteditable='true'], input[type='text'], input[type='number'], input:not([type])"
            )
            for i in range(text_inputs.count()):
                inp = text_inputs.nth(i)
                try:
                    if inp.is_visible(timeout=300):
                        val = ""
                        if any(k in last_bot_text for k in ["ctc", "salary", "lacs", "lakh"]):
                            if "invalid" in last_bot_text:
                                val = "skip"
                            elif "expected" in last_bot_text:
                                val = str(prof.expected_ctc_lacs)
                            else:
                                val = "0"
                        elif any(k in last_bot_text for k in ["experience", "years", "month"]):
                            val = str(prof.experience_years)
                        elif "notice" in last_bot_text:
                            val = str(prof.notice_period_days)
                        else:
                            llm_ans = answer_screening_question(
                                last_bot_text, input_type="text",
                                profile=prof, llm_config=getattr(config, "llm", None),
                            )
                            val = str(llm_ans) if llm_ans else "0"

                        inp.click()
                        page.wait_for_timeout(300)
                        try:
                            inp.fill("")
                        except Exception:
                            pass
                        inp.press_sequentially(val, delay=80)
                        log_message(f"      ✓ Entered '{val}' in input field", log_file)
                        page.wait_for_timeout(300)
                        _click_save_button(page, log_file)
                        answered = True
                        page.wait_for_timeout(800)
                        break
                except Exception as e:
                    log_message(f"      ✗ Error filling text input: {e}", log_file)

        # 6. Check if Save / Submit button is active independently
        if not answered:
            save_btns = page.locator(
                "div.sendMsg:not(.disabled), .sendMsg:not(.disabled), button:has-text('Save and Apply'), button:has-text('Save & Apply'), button:has-text('Save'):not([disabled])"
            )
            for sb_idx in range(save_btns.count()):
                sb = save_btns.nth(sb_idx)
                try:
                    if sb.is_visible(timeout=300):
                        sb.click(force=True, timeout=2000)
                        log_message("      ✓ Clicked enabled Save button", log_file)
                        answered = True
                        page.wait_for_timeout(1500)
                        break
                except Exception:
                    pass

        # 7. Check if success confirmed after this turn
        for sel in success_selectors:
            try:
                if page.locator(sel).first.is_visible(timeout=1000):
                    log_message("      ✓ Success confirmed after turn!", log_file)
                    return True
            except Exception:
                continue

        if not answered:
            # Check if post-apply upsell screen (Naukri Campus AI prep) appeared
            for upsell_sel in [
                "text='Boost your interview preparation with AI'",
                "text='For which role do you want to prepare'",
                "div:has-text('Boost your interview preparation')",
                "div:has-text('interview preparation with AI')",
                "button:has-text('Customise preparation')",
                "button:has-text('Customise Preparation')",
            ]:
                try:
                    if page.locator(upsell_sel).first.is_visible(timeout=500):
                        log_message("      ✓ Application confirmed (post-apply Naukri Campus screen detected)!", log_file)
                        return True
                except Exception:
                    pass
            log_message("      ⚠️  No answerable inputs or options found in this step", log_file)
            break

    # Final check: is drawer closed or success visible?
    for sel in success_selectors:
        try:
            if page.locator(sel).first.is_visible(timeout=1000):
                return True
        except Exception:
            pass

    return False


# ── Cover Letter / Recruiter Note Helper ─────────────────────────────────

_COVER_LETTER_SELECTORS = [
    "textarea[placeholder*='note']",
    "textarea[placeholder*='cover']",
    "textarea[placeholder*='Cover']",
    "textarea[placeholder*='message']",
    "textarea[placeholder*='Note']",
    "div[class*='coverLetter'] textarea",
    "div[class*='cover-letter'] textarea",
    "textarea[name*='coverLetter']",
    "textarea[name*='note']",
    "#coverLetter",
]

_DEFAULT_COVER_LETTER = (
    "I am a Data Analyst fresher with strong skills in Python, SQL, Excel, "
    "Power BI, and Tableau. I am eager to contribute to your team and can join "
    "immediately. Please find my profile attached. Thank you for this opportunity."
)


def _try_fill_cover_letter(page, job_title: str, config, log_file: str = None) -> None:
    """
    Fill the optional recruiter note / cover letter textarea if present.

    Reads `profile.cover_letter_note` from config (plain string). Falls back
    to _DEFAULT_COVER_LETTER. Safe no-op if no textarea is found.
    """
    note = ""
    try:
        note = getattr(config.profile, "cover_letter_note", "") or ""
    except Exception:
        pass
    note = note.strip() or _DEFAULT_COVER_LETTER

    for sel in _COVER_LETTER_SELECTORS:
        try:
            el = page.locator(sel).first
            if el.is_visible(timeout=500):
                current = el.input_value(timeout=500) if hasattr(el, "input_value") else ""
                if current.strip():
                    return  # Already filled — don't overwrite
                el.click()
                page.wait_for_timeout(200)
                el.fill(note)
                log_message(f"    ✍️  Cover letter / recruiter note filled", log_file)
                page.wait_for_timeout(300)
                return
        except Exception:
            continue


# ── Core apply logic with proper detection ────────────────────────────────


def apply_to_job(page, job_url: str, job_title: str, job_company: str,
                 config, log_file: str, dry_run: bool = False,
                 applied_urls=None, applied_pairs=None):
    """
    Navigate to a job listing and attempt to apply.

    Returns one of:
      "applied"            – Confirmed success message seen
      "already_applied"    – Already applied indicator detected
      ("external_redirect", url) – Opened external company site
      "needs_review"       – Multi-step form detected
      "uncertain"          – Could not confirm outcome
      "expired"            – Job listing is expired
      "failed"             – Error or apply button not found
    """
    screenshot_dir = config.paths.screenshot_dir
    screenshot_on_fail = config.apply.screenshot_on_failure
    history_csv = config.paths.applied_history

    # ── Check persistent applied history first (uses pre-loaded sets) ──
    if is_already_applied(job_url, job_company, job_title,
                          applied_urls=applied_urls,
                          applied_pairs=applied_pairs):
        log_message(f"    ⚠️  Already in applied history — skipping: {job_title}", log_file)
        return "already_applied"

    try:
        log_message(f"  → Navigating to: {job_title}", log_file)
        nav_ok = False
        for attempt in range(2):
            try:
                page.goto(job_url, wait_until="domcontentloaded", timeout=30000)
                nav_ok = True
                break
            except Exception as e:
                if attempt == 0:
                    log_message(f"    ⚠️ Initial navigation failed ({e}), retrying in 3s...", log_file)
                    page.wait_for_timeout(3000)
                else:
                    raise
        page.wait_for_timeout(3000)

        # ── Pre-click: check if already applied on Naukri ──
        for sel in ALREADY_APPLIED_SELECTORS:
            try:
                if page.locator(sel).first.is_visible(timeout=1000):
                    log_message(f"    ⚠️  Already applied — skipping: {job_title}", log_file)
                    record_applied_job(
                        job_url, job_title, job_company, "already_applied",
                        notes="Detected on job page pre-click", history_path=history_csv,
                    )
                    return "already_applied"
            except Exception:
                continue

        # ── Pre-click: check if job is expired ──
        for sel in EXPIRED_SELECTORS:
            try:
                if page.locator(sel).first.is_visible(timeout=500):
                    log_message(f"    ⚠️  Job listing is expired: {job_title}", log_file)
                    return "failed"
            except Exception:
                continue

        # ── Find the Apply button ──
        apply_button = None
        for attempt in range(4):
            for sel in APPLY_BUTTON_SELECTORS:
                try:
                    el = page.locator(sel)
                    if el.count() > 0 and el.first.is_visible(timeout=1000):
                        apply_button = el.first
                        break
                except Exception:
                    continue
            if apply_button:
                break
            page.wait_for_timeout(2000)

        if not apply_button:
            # Check if job is expired
            is_expired = False
            for exp_sel in EXPIRED_SELECTORS:
                try:
                    if page.locator(exp_sel).first.is_visible(timeout=500):
                        is_expired = True
                        break
                except Exception:
                    continue
            if is_expired:
                log_message(f"    ⚠️ Job posting has expired: {job_title}", log_file)
                record_applied_job(job_url, job_title, job_company, status="expired", history_path=history_csv)
                return "expired"

            log_message(f"    ✗ Apply button not found for: {job_title}", log_file)
            if screenshot_on_fail:
                sp = take_screenshot(page, screenshot_dir, f"no_button_{job_title}")
                if sp:
                    log_message(f"      📸 Screenshot: {sp}", log_file)
            return "failed"

        # ── Check for external apply link ──
        external_url = None
        try:
            btn_text = apply_button.inner_text(timeout=1000).strip().lower()
            if "company site" in btn_text or "external" in btn_text:
                try:
                    external_url = apply_button.get_attribute("href", timeout=1000)
                except Exception:
                    pass
                log_message(
                    f"    🔗 External application link detected: {job_title}",
                    log_file,
                )
                if screenshot_on_fail:
                    take_screenshot(page, screenshot_dir, f"external_{job_title}")
                return "external_redirect", external_url
        except Exception:
            pass

        # ── DRY RUN: stop before clicking ──
        if dry_run:
            log_message(f"    🔍 [DRY RUN] Would apply to: {job_title}", log_file)
            return "dry_run"

        # ── Click Apply ──
        pages_before = list(page.context.pages)
        try:
            apply_button.scroll_into_view_if_needed(timeout=2000)
        except Exception:
            pass
        apply_button.click(force=True)

        # Fast early-exit: wait up to 3s for success or already-applied signal
        # before falling through to the slower per-selector loop.
        try:
            page.wait_for_selector(
                ", ".join(SUCCESS_SELECTORS[:5] + ALREADY_APPLIED_SELECTORS[:3]
                          + [s for s in CHATBOT_DRAWER_SELECTORS]),
                timeout=3000,
            )
        except Exception:
            pass  # Timeout is fine — continue to signal detection below

        # ── Optional: Fill recruiter note / cover letter if present ─────────────
        _try_fill_cover_letter(page, job_title, config, log_file)

        # ── Post-click: check for new tab ──
        current_pages = list(page.context.pages)
        new_tabs = [p for p in current_pages if p not in pages_before]

        active_page = page
        if new_tabs:
            active_page = new_tabs[-1]
            try:
                active_page.wait_for_load_state("domcontentloaded", timeout=10000)
            except Exception:
                pass
            log_message("    ↗ Application opened in new tab", log_file)

            try:
                new_url = active_page.url
                if new_url and "naukri.com" not in new_url:
                    log_message(
                        f"    🔗 Redirected to external site: {new_url[:80]}",
                        log_file,
                    )
                    try:
                        active_page.close()
                    except Exception:
                        pass
                    return "external_redirect", new_url
            except Exception:
                pass

        # ── Post-click: detect outcome (ordered by priority) ──

        # Signal 1: Success confirmation
        for sel in SUCCESS_SELECTORS:
            try:
                if active_page.locator(sel).first.is_visible(timeout=2000):
                    log_message(f"    ✓ Successfully applied to: {job_title}", log_file)
                    record_applied_job(
                        job_url, job_title, job_company, "applied",
                        notes="Direct apply confirmed", history_path=history_csv,
                    )
                    if new_tabs and active_page != page:
                        try:
                            active_page.close()
                        except Exception:
                            pass
                    return "applied"
            except Exception:
                continue

        # Signal 2: Already applied (post-click)
        for sel in ALREADY_APPLIED_SELECTORS:
            try:
                if active_page.locator(sel).first.is_visible(timeout=1000):
                    log_message(f"    ⚠️  Already applied (post-click): {job_title}", log_file)
                    record_applied_job(
                        job_url, job_title, job_company, "already_applied",
                        notes="Detected post-click", history_path=history_csv,
                    )
                    if new_tabs and active_page != page:
                        try:
                            active_page.close()
                        except Exception:
                            pass
                    return "already_applied"
            except Exception:
                continue

        # Signal 3: Chatbot drawer / screening questionnaire
        chatbot_found = False
        for c_sel in CHATBOT_DRAWER_SELECTORS:
            try:
                if active_page.locator(c_sel).first.is_visible(timeout=1500):
                    chatbot_found = True
                    break
            except Exception:
                continue

        if chatbot_found:
            answered = handle_chatbot_questionnaire(active_page, config, log_file)
            if answered:
                log_message(f"    ✓ Chatbot completed — successfully applied to: {job_title}", log_file)
                record_applied_job(
                    job_url, job_title, job_company, "applied",
                    notes="Applied via chatbot questionnaire", history_path=history_csv,
                )
                if new_tabs and active_page != page:
                    try:
                        active_page.close()
                    except Exception:
                        pass
                return "applied"
            else:
                log_message(
                    f"    📝 Chatbot questionnaire needs manual review: {job_title}",
                    log_file,
                )
                if screenshot_on_fail:
                    sp = take_screenshot(active_page, screenshot_dir, f"form_{job_title}")
                    if sp:
                        log_message(f"      📸 Screenshot: {sp}", log_file)
                if new_tabs and active_page != page:
                    try:
                        active_page.close()
                    except Exception:
                        pass
                return "needs_review"

        # Signal 4: General Multi-step form (e.g. external upload)
        form_selectors = [
            "input[type='file']",
            "textarea",
            "div:has-text('screening questions')",
            "div:has-text('Upload Resume')",
        ]
        for sel in form_selectors:
            try:
                if active_page.locator(sel).first.is_visible(timeout=1000):
                    log_message(
                        f"    📝 Multi-step form detected — needs manual review: {job_title}",
                        log_file,
                    )
                    if screenshot_on_fail:
                        sp = take_screenshot(
                            active_page, screenshot_dir, f"form_{job_title}"
                        )
                        if sp:
                            log_message(f"      📸 Screenshot: {sp}", log_file)
                    if new_tabs and active_page != page:
                        try:
                            active_page.close()
                        except Exception:
                            pass
                    return "needs_review"
            except Exception:
                continue

        # Signal 5: Apply button is now gone → likely success
        button_gone = True
        for sel in APPLY_BUTTON_SELECTORS[:3]:
            try:
                if active_page.locator(sel).first.is_visible(timeout=1000):
                    button_gone = False
                    break
            except Exception:
                continue

        if button_gone:
            log_message(
                f"    ✓ Apply button disappeared — likely applied: {job_title}",
                log_file,
            )
            record_applied_job(
                job_url, job_title, job_company, "applied",
                notes="Apply button disappeared", history_path=history_csv,
            )
            if new_tabs and active_page != page:
                try:
                    active_page.close()
                except Exception:
                    pass
            return "applied"

        # Signal 6: Nothing matched → UNCERTAIN
        log_message(
            f"    ❓ Could not confirm outcome — marked uncertain: {job_title}",
            log_file,
        )
        if screenshot_on_fail:
            sp = take_screenshot(active_page, screenshot_dir, f"uncertain_{job_title}")
            if sp:
                log_message(f"      📸 Screenshot: {sp}", log_file)
        if new_tabs and active_page != page:
            try:
                active_page.close()
            except Exception:
                pass
        return "uncertain"

    except Exception as e:
        log_message(f"    ✗ Error applying to {job_title}: {e}", log_file)
        if screenshot_on_fail:
            try:
                take_screenshot(page, screenshot_dir, f"error_{job_title}")
            except Exception:
                pass
        return "failed"


# ── Batch apply with checkpoint ───────────────────────────────────────────


def apply_jobs(dry_run: bool = False, resume: bool = False, config=None):
    """
    Apply to top jobs with checkpoint-based crash recovery and history tracking.

    Parameters
    ----------
    dry_run : bool
        If True, navigate and find buttons but don't click Apply.
    resume : bool
        If True, resume from existing checkpoint (skip completed jobs).
    config : Config, optional
    """
    if config is None:
        config = get_config()

    log_file = config.paths.log_file
    checkpoint_path = config.paths.checkpoint_file
    top_jobs_csv = config.paths.top_jobs

    batch_size = config.apply.batch_size
    delay_jobs = config.apply.delay_between_jobs
    delay_batches = config.apply.delay_between_batches

    mode_label = "[DRY RUN] " if dry_run else ""
    log_message(f"\n🚀 {mode_label}Starting Naukri Job Application Engine", log_file)
    log_message(
        f"   Batch size: {batch_size} | Delay: {delay_jobs}s between jobs | "
        f"{delay_batches}s between batches",
        log_file,
    )

    # Validate CSV exists
    if not os.path.exists(top_jobs_csv):
        log_message(f"✗ {top_jobs_csv} not found. Run filter first.", log_file)
        return

    # ── Create or load checkpoint ──
    history_csv = config.paths.applied_history
    if resume:
        cp = load_checkpoint(checkpoint_path)
        if not cp:
            log_message("ℹ️  No checkpoint found — starting fresh", log_file)
            cp = create_checkpoint(top_jobs_csv, checkpoint_path, history_path=history_csv)
        else:
            log_message("♻️  Resuming from existing checkpoint", log_file)
    else:
        cp = create_checkpoint(top_jobs_csv, checkpoint_path, history_path=history_csv)

    pending = get_pending_jobs(cp)
    if not pending:
        log_message("✓ All jobs already processed — nothing to do.", log_file)
        summary = get_summary(cp)
        _print_summary(summary, log_file)
        return

    log_message(f"   {len(pending)} jobs pending\n", log_file)

    # Pre-load applied history once (BUG-2 fix: avoids re-reading CSV per job)
    from history import load_applied_set
    applied_urls, applied_pairs = load_applied_set(config.paths.applied_history)

    # ── Launch browser and apply ──
    with sync_playwright() as p:
        context = p.chromium.launch_persistent_context(
            config.browser.profile_dir,
            headless=config.browser.headless,
            args=STEALTH_BROWSER_ARGS,
            ignore_default_args=STEALTH_IGNORE_DEFAULT_ARGS,
        )
        apply_stealth(context)
        page = context.pages[0] if context.pages else context.new_page()
        page.set_viewport_size({
            "width": config.browser.viewport_width,
            "height": config.browser.viewport_height,
        })

        # Login
        login_to_naukri(
            page,
            email=config.naukri_email,
            password=config.naukri_password,
            log_file=log_file,
        )

        batch_count = 0
        jobs_in_batch = 0

        for i, (url, info) in enumerate(pending):
            # Batch boundary
            if jobs_in_batch >= batch_size and i < len(pending):
                batch_count += 1
                log_message(
                    f"\n⏳ Batch {batch_count} complete — "
                    f"waiting {delay_batches}s before next batch...",
                    log_file,
                )
                time.sleep(delay_batches)
                jobs_in_batch = 0

            # Apply
            title = info.get("title", "Unknown")
            company = info.get("company", "")
            log_message(
                f"\n[{i + 1}/{len(pending)}] {title} @ {company}",
                log_file,
            )

            result = apply_to_job(
                page, url, title, company, config, log_file, dry_run=dry_run,
                applied_urls=applied_urls, applied_pairs=applied_pairs,
            )

            # Normalize tuple returns (external_redirect returns (status, url))
            if isinstance(result, tuple):
                result = result[0]

            # Update checkpoint immediately (crash-safe)
            if not dry_run:
                update_job_status(cp, url, result, checkpoint_path)

            jobs_in_batch += 1

            # Delay between jobs
            if i < len(pending) - 1:
                log_message(
                    f"  ⏳ Waiting {delay_jobs}s...",
                    log_file,
                )
                time.sleep(delay_jobs)

        context.close()

    # ── Final summary ──
    summary = get_summary(cp)
    log_message(f"\n{'='*70}", log_file)
    log_message(f"✓ {mode_label}ALL JOBS PROCESSED", log_file)
    _print_summary(summary, log_file)
    log_message(f"{'='*70}\n", log_file)

    # Save progress CSV
    _save_progress_csv(summary, config.paths.progress_csv)

    # Archive checkpoint
    if not dry_run and summary.get("pending", 0) == 0:
        archive_checkpoint(checkpoint_path)


def _print_summary(summary: dict, log_file: str = None):
    """Print a formatted summary of job statuses."""
    total = summary.get("total", 0)
    applied = summary.get("applied", 0)
    log_message(f"  • Total:             {total}", log_file)
    log_message(f"  • ✓ Applied:         {applied}", log_file)
    log_message(f"  • ⚠ Already applied: {summary.get('already_applied', 0)}", log_file)
    log_message(f"  • 🔗 External:       {summary.get('external_redirect', 0)}", log_file)
    log_message(f"  • 📝 Needs review:   {summary.get('needs_review', 0)}", log_file)
    log_message(f"  • ❓ Uncertain:      {summary.get('uncertain', 0)}", log_file)
    log_message(f"  • ✗ Failed:          {summary.get('failed', 0)}", log_file)
    log_message(f"  • ⏳ Pending:        {summary.get('pending', 0)}", log_file)
    if total > 0:
        rate = (applied / total) * 100
        log_message(f"  • Success rate:      {rate:.1f}%", log_file)


def _save_progress_csv(summary: dict, path: str):
    """Append run summary to the progress CSV with proper headers."""
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    header_needed = not os.path.exists(path) or os.path.getsize(path) == 0
    row = pd.DataFrame([{
        "timestamp": datetime.now().isoformat(),
        "applied": summary.get("applied", 0),
        "already_applied": summary.get("already_applied", 0),
        "external_redirect": summary.get("external_redirect", 0),
        "needs_review": summary.get("needs_review", 0),
        "uncertain": summary.get("uncertain", 0),
        "failed": summary.get("failed", 0),
        "total": summary.get("total", 0),
    }])
    row.to_csv(path, mode="a", index=False, header=header_needed)



# ── Batch apply for pipeline (returns categorized results) ────────────────


def apply_batch(page, jobs_df, config, dry_run=False, log_file=None):
    """
    Apply to a batch of jobs and return categorized results.

    Unlike apply_jobs(), this function:
      - Uses an already-open browser page (no browser launch/close)
      - Takes a DataFrame of jobs (not a CSV path)
      - Returns a dict of categorized results with job details
      - Does NOT use the checkpoint system (pipeline manages state)

    Parameters
    ----------
    page : playwright Page
        Already-authenticated browser page.
    jobs_df : pd.DataFrame
        Jobs to apply to (must have: url, title, company, location, etc.)
    config : Config
    dry_run : bool
    log_file : str, optional

    Returns
    -------
    dict
        {
          "applied": [{"title", "company", "url", "location"}, ...],
          "external_redirect": [{"title", "company", "url", "location", "external_url"}, ...],
          "already_applied": [...],
          "needs_review": [...],
          "failed": [...],
          "uncertain": [...],
          "expired": [...],
        }
    """
    if log_file is None:
        log_file = config.paths.log_file

    delay_jobs = config.apply.delay_between_jobs
    delay_batches = config.apply.delay_between_batches
    batch_size = config.apply.batch_size

    # Pre-load applied history once
    from history import load_applied_set
    applied_urls, applied_pairs = load_applied_set(config.paths.applied_history)

    results = {
        "applied": [],
        "external_redirect": [],
        "already_applied": [],
        "needs_review": [],
        "failed": [],
        "uncertain": [],
        "expired": [],
    }

    total = len(jobs_df)
    jobs_in_mini_batch = 0

    for idx, (_, row) in enumerate(jobs_df.iterrows()):
        url = str(row.get("url", ""))
        title = str(row.get("title", "Unknown"))
        company = str(row.get("company", ""))
        location = str(row.get("location", ""))

        if not url or not url.startswith("http"):
            continue

        # Mini-batch boundary (anti-bot delays, ±20% jitter)
        if jobs_in_mini_batch >= batch_size and idx < total:
            log_message(
                f"\n  ⏳ Mini-batch pause — waiting {delay_batches}s...",
                log_file,
            )
            time.sleep(_jitter(delay_batches))
            jobs_in_mini_batch = 0

        log_message(
            f"\n[{idx + 1}/{total}] {title} @ {company}",
            log_file,
        )

        # Pre-flight: skip jobs already identified as external during scraping
        if str(row.get("apply_type", "direct")).lower() == "external":
            log_message(
                f"  ⏩ Skipped — external application (company site redirect)",
                log_file,
            )
            results["external_redirect"].append({
                "url": url, "title": title, "company": company,
                "location": location, "status": "external_redirect",
            })
            continue

        raw_result = apply_to_job(
            page, url, title, company, config, log_file,
            dry_run=dry_run,
            applied_urls=applied_urls, applied_pairs=applied_pairs,
        )

        # Normalize result: may be string or (status, external_url) tuple
        external_url = None
        if isinstance(raw_result, tuple):
            status, external_url = raw_result[0], raw_result[1]
        else:
            status = raw_result

        # Build job record
        job_record = {
            "title": title,
            "company": company,
            "url": url,
            "location": location,
            "status": status,
        }

        if status == "external_redirect":
            job_record["external_url"] = external_url or ""
            results["external_redirect"].append(job_record)
        elif status in results:
            results[status].append(job_record)
        else:
            results.setdefault(status, []).append(job_record)

        jobs_in_mini_batch += 1

        # Delay between jobs (with ±20% jitter)
        if idx < total - 1:
            time.sleep(_jitter(delay_jobs))

    return results




def main():
    apply_jobs(dry_run=False, resume=False)


if __name__ == "__main__":
    main()
