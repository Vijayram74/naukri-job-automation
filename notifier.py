"""
Notification module for Naukri Automation.

Sends pipeline completion alerts via:
  - Telegram Bot (free, instant, works in India)
  - Discord Webhook (free, instant)

Setup (pick one or both):
  1. Telegram:
       a. Message @BotFather on Telegram → /newbot → get your BOT_TOKEN
       b. Message your bot once, then visit:
          https://api.telegram.org/bot<BOT_TOKEN>/getUpdates
          to get your CHAT_ID
       c. Add to .env:
            TELEGRAM_BOT_TOKEN=your_bot_token_here
            TELEGRAM_CHAT_ID=your_chat_id_here

  2. Discord:
       a. Server Settings → Integrations → Webhooks → New Webhook → Copy URL
       b. Add to .env:
            DISCORD_WEBHOOK_URL=https://discord.com/api/webhooks/...

If neither is configured, notify() silently does nothing (no errors).
"""

from __future__ import annotations

import json
import os
import ssl
import urllib.request
import urllib.error
from datetime import datetime
from typing import Optional


# ── Load from environment ────────────────────────────────────────────────

def _env(key: str) -> str:
    return os.getenv(key, "").strip()


# ── Telegram ─────────────────────────────────────────────────────────────

def _send_telegram(message: str, bot_token: str, chat_id: str) -> bool:
    """Send a Telegram message. Returns True on success."""
    url = f"https://api.telegram.org/bot{bot_token}/sendMessage"
    payload = json.dumps({
        "chat_id": chat_id,
        "text": message,
        "parse_mode": "HTML",
    }).encode("utf-8")
    headers = {"Content-Type": "application/json"}
    try:
        req = urllib.request.Request(url, data=payload, headers=headers, method="POST")
        ctx = ssl.create_default_context()
        with urllib.request.urlopen(req, timeout=10, context=ctx) as resp:
            result = json.loads(resp.read().decode())
            return result.get("ok", False)
    except Exception as e:
        print(f"⚠️  Telegram notification failed: {e}")
        return False


# ── Discord ───────────────────────────────────────────────────────────────

def _send_discord(message: str, webhook_url: str) -> bool:
    """Send a Discord webhook message. Returns True on success."""
    payload = json.dumps({"content": message}).encode("utf-8")
    headers = {"Content-Type": "application/json"}
    try:
        req = urllib.request.Request(
            webhook_url, data=payload, headers=headers, method="POST"
        )
        ctx = ssl.create_default_context()
        with urllib.request.urlopen(req, timeout=10, context=ctx) as resp:
            # Discord returns 204 No Content on success
            return resp.status in (200, 204)
    except Exception as e:
        print(f"⚠️  Discord notification failed: {e}")
        return False


# ── Public API ────────────────────────────────────────────────────────────

def notify(
    total_applied: int,
    total_scraped: int,
    total_external: int,
    total_already: int,
    total_failed: int,
    roles_done: int,
    total_roles: int,
    duration_minutes: float = 0,
    extra: str = "",
) -> None:
    """
    Send a pipeline completion notification to all configured channels.

    Called at the end of run_role_pipeline(). Silently skips any channel
    that is not configured in .env.

    Parameters
    ----------
    total_applied : int
    total_scraped : int
    total_external : int
    total_already : int
    total_failed : int
    roles_done : int
    total_roles : int
    duration_minutes : float
    extra : str
        Optional extra line appended to the message (e.g. error summary).
    """
    now = datetime.now().strftime("%Y-%m-%d %H:%M")
    success_rate = (total_applied / total_scraped * 100) if total_scraped > 0 else 0

    # ── Build message ──
    lines = [
        f"🤖 <b>Naukri Pipeline Complete</b>  [{now}]",
        "",
        f"✅ Applied:        {total_applied}",
        f"📋 Scraped:        {total_scraped}",
        f"⚠️  Already done:  {total_already}",
        f"🔗 External:       {total_external}",
        f"✗  Failed:         {total_failed}",
        f"📊 Success rate:   {success_rate:.1f}%",
        f"🎯 Roles:          {roles_done}/{total_roles}",
    ]
    if duration_minutes:
        lines.append(f"⏱  Duration:       {duration_minutes:.0f} min")
    if extra:
        lines.append("")
        lines.append(extra)

    telegram_msg = "\n".join(lines)
    # Discord uses plain text (no HTML tags)
    discord_msg = telegram_msg.replace("<b>", "**").replace("</b>", "**")

    sent_any = False

    # ── Telegram ──
    bot_token = _env("TELEGRAM_BOT_TOKEN")
    chat_id = _env("TELEGRAM_CHAT_ID")
    if bot_token and chat_id:
        ok = _send_telegram(telegram_msg, bot_token, chat_id)
        if ok:
            print("📱 Telegram notification sent!")
            sent_any = True

    # ── Discord ──
    webhook_url = _env("DISCORD_WEBHOOK_URL")
    if webhook_url:
        ok = _send_discord(discord_msg, webhook_url)
        if ok:
            print("💬 Discord notification sent!")
            sent_any = True

    if not sent_any and (bot_token or webhook_url):
        print("⚠️  No notifications delivered (check your .env tokens).")


def notify_error(error_msg: str, context: str = "Pipeline") -> None:
    """Send a quick error alert to all configured channels."""
    now = datetime.now().strftime("%Y-%m-%d %H:%M")
    message = (
        f"🚨 <b>Naukri Automation Error</b>  [{now}]\n\n"
        f"Context: {context}\n"
        f"Error:   {error_msg[:300]}"
    )
    discord_msg = message.replace("<b>", "**").replace("</b>", "**")

    bot_token = _env("TELEGRAM_BOT_TOKEN")
    chat_id = _env("TELEGRAM_CHAT_ID")
    if bot_token and chat_id:
        _send_telegram(message, bot_token, chat_id)

    webhook_url = _env("DISCORD_WEBHOOK_URL")
    if webhook_url:
        _send_discord(discord_msg, webhook_url)


# ── Quick test ─────────────────────────────────────────────────────────────

if __name__ == "__main__":
    print("Testing notifier...")
    notify(
        total_applied=42, total_scraped=180, total_external=12,
        total_already=15, total_failed=3, roles_done=11, total_roles=11,
        duration_minutes=87,
        extra="Test notification from notifier.py"
    )
