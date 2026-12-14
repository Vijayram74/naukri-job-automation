"""
Lightweight AI/LLM Fallback Answerer for Job Applications.

Provides semantic reasoning for complex screening questions and chatbot
prompts that cannot be handled by deterministic heuristics.

Supports:
  - Ollama (local, default — private, free, no API key required)
  - OpenRouter
  - OpenAI
  - Groq

Zero heavy dependencies (uses standard library urllib).
If LLM is disabled, unconfigured, or the request fails, it gracefully
returns None so the caller falls back to deterministic rule-based answers.
"""

from __future__ import annotations

import json
import os
import re
import ssl
import urllib.request
import urllib.error
from typing import Any, Dict, List, Optional


PROVIDER_URLS = {
    "openrouter": "https://openrouter.ai/api/v1/chat/completions",
    "openai": "https://api.openai.com/v1/chat/completions",
    "groq": "https://api.groq.com/openai/v1/chat/completions",
    "ollama": "http://localhost:11434/v1/chat/completions",
}

# ── Per-run LLM call budget & response cache ──────────────────────────────
_llm_call_count = 0
_LLM_MAX_CALLS_PER_RUN = 100  # Safety cap to prevent runaway costs
_response_cache: Dict[tuple, str] = {}
_CACHE_MAX_SIZE = 128



def get_api_key(provider: str = "openrouter", explicit_key: str = "") -> str:
    """Retrieve API key from explicit config or standard environment variables."""
    if explicit_key and explicit_key.strip():
        return explicit_key.strip()

    provider_lower = provider.lower()
    if provider_lower == "openrouter":
        return os.getenv("OPENROUTER_API_KEY", "").strip()
    elif provider_lower == "openai":
        return os.getenv("OPENAI_API_KEY", "").strip()
    elif provider_lower == "groq":
        return os.getenv("GROQ_API_KEY", "").strip()
    elif provider_lower == "ollama":
        return "ollama"  # Ollama usually does not require a key

    # Fallback search across common keys
    return (
        os.getenv("OPENROUTER_API_KEY", "").strip()
        or os.getenv("OPENAI_API_KEY", "").strip()
        or os.getenv("GROQ_API_KEY", "").strip()
    )


def build_candidate_summary(profile_config: Any) -> str:
    """Build a compact textual representation of the candidate for LLM context."""
    if not profile_config:
        return "Candidate is an entry-level Data / Business Analyst located in Bangalore, India."

    # If structured profile exists in config
    sp = getattr(profile_config, "structured_profile", None)
    if isinstance(sp, dict) and sp:
        return json.dumps(sp, indent=2)

    # Fallback to standard ProfileConfig attributes
    summary = {
        "gender": getattr(profile_config, "gender", "Male"),
        "total_experience_years": getattr(profile_config, "experience_years", "0"),
        "current_ctc_lacs": getattr(profile_config, "current_ctc_lacs", "0"),
        "expected_ctc_lacs": getattr(profile_config, "expected_ctc_lacs", "4"),
        "notice_period": getattr(profile_config, "notice_period_text", "15 Days"),
        "primary_domain": "Data Analyst / Business Analyst / BI / Data Engineering",
        "willing_to_relocate": True,
        "location": "Bangalore, India",
    }
    return json.dumps(summary, indent=2)


def answer_screening_question(
    question: str,
    options: Optional[List[str]] = None,
    input_type: str = "options",  # "options", "number", or "text"
    profile: Any = None,
    llm_config: Any = None,
    timeout: int = 8,
) -> Optional[str]:
    """
    Query an LLM to answer a job screening or chatbot question.

    Returns
    -------
    str or None
        The selected option or answer string. Returns None if LLM is disabled,
        unconfigured, or encounters an error.
    """
    # Respect the enabled flag first
    enabled = getattr(llm_config, "enabled", True) if llm_config else True
    if not enabled:
        return None

    provider = getattr(llm_config, "provider", "ollama") if llm_config else "ollama"
    model = getattr(llm_config, "model", "qwen2.5:14b") if llm_config else "qwen2.5:14b"
    temperature = getattr(llm_config, "temperature", 0.0) if llm_config else 0.0
    explicit_key = getattr(llm_config, "api_key", "") if llm_config else ""

    api_key = get_api_key(provider, explicit_key)
    if not api_key:
        return None  # No key available for cloud provider; skip LLM fallback

    url = PROVIDER_URLS.get(provider.lower(), PROVIDER_URLS["openrouter"])
    candidate_profile_text = build_candidate_summary(profile)

    system_prompt = (
        "You are a job application assistant for a fresher Data Analyst candidate in India. "
        "Answer job screening questions honestly and strategically to maximize shortlisting chances. "
        "The candidate has 0-1 years of experience, knows Python, SQL, Excel, Power BI, and Tableau. "
        "They are open to immediate joining, located in Pune/Hyderabad/Bangalore. "
        "Return ONLY the concise answer — no explanations, no preamble."
    )

    if input_type == "options" and options:
        user_prompt = (
            f"Candidate Profile:\n{candidate_profile_text}\n\n"
            f"Recruiter Screening Question: \"{question}\"\n\n"
            f"Available Options:\n" + "\n".join(f"- {opt}" for opt in options) + "\n\n"
            "Select the single best option for this candidate from the list above. "
            "Reply with EXACTLY the chosen option text and nothing else."
        )
    elif input_type == "number":
        user_prompt = (
            f"Candidate Profile:\n{candidate_profile_text}\n\n"
            f"Recruiter Screening Question: \"{question}\"\n\n"
            "Provide the appropriate numeric answer (digits only) for this question based on the profile. "
            "Reply with ONLY the number (e.g. 0, 15, 30, 4)."
        )
    else:
        user_prompt = (
            f"Candidate Profile:\n{candidate_profile_text}\n\n"
            f"Recruiter Screening Question: \"{question}\"\n\n"
            "Provide a short, professional answer (1-2 sentences max) suitable for an online application form."
        )

    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
        "temperature": temperature,
        "max_tokens": 100,
    }

    # Build request headers
    # Ollama does not require authentication; skip the Authorization header.
    headers: dict = {"Content-Type": "application/json"}
    if provider.lower() != "ollama":
        headers["Authorization"] = f"Bearer {api_key}"
    if provider.lower() == "openrouter":
        headers["HTTP-Referer"] = "https://github.com/naukri-automation"
        headers["X-Title"] = "Naukri Automation"

    # ── Check cache before querying LLM ──
    cache_key = (
        question.lower().strip(),
        tuple(sorted(options)) if options else (),
        input_type,
    )
    if cache_key in _response_cache:
        return _response_cache[cache_key]

    try:
        global _llm_call_count
        _llm_call_count += 1
        if _llm_call_count >= _LLM_MAX_CALLS_PER_RUN:
            print(f"⚠️  LLM call budget exhausted ({_LLM_MAX_CALLS_PER_RUN} calls). Skipping.")
            return None

        req = urllib.request.Request(
            url,
            data=json.dumps(payload).encode("utf-8"),
            headers=headers,
            method="POST",
        )
        # Use SSL context only for HTTPS; Ollama and any local endpoint use plain HTTP.
        ssl_ctx = ssl.create_default_context() if url.startswith("https") else None
        with urllib.request.urlopen(req, timeout=timeout, context=ssl_ctx) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            answer = data["choices"][0]["message"]["content"].strip()

            # Clean output
            answer = answer.strip("\"'").strip()

            # If selecting from options, ensure match or fuzzy match
            if input_type == "options" and options:
                # 1. Exact match (case insensitive)
                for opt in options:
                    if opt.strip().lower() == answer.lower():
                        _response_cache[cache_key] = opt
                        if len(_response_cache) > _CACHE_MAX_SIZE:
                            _response_cache.pop(next(iter(_response_cache)))
                        return opt
                # 2. Substring match
                for opt in options:
                    if opt.strip().lower() in answer.lower() or answer.lower() in opt.strip().lower():
                        _response_cache[cache_key] = opt
                        if len(_response_cache) > _CACHE_MAX_SIZE:
                            _response_cache.pop(next(iter(_response_cache)))
                        return opt
                # If model answered something else, pick first option
                return options[0]

            _response_cache[cache_key] = answer
            if len(_response_cache) > _CACHE_MAX_SIZE:
                _response_cache.pop(next(iter(_response_cache)))
            return answer
    except Exception as e:
        # Graceful failure: log and return None so caller uses rule-based heuristic
        hint = ""
        if provider.lower() == "ollama" and "connection" in str(e).lower():
            hint = " (Is Ollama running? Run: ollama serve)"
        print(f"⚠️  LLM fallback failed ({provider}): {type(e).__name__}: {e}{hint}")
        return None
