"""AI provider layer: Claude (Anthropic) and Gemini (Google), plus a demo provider.

Uses raw REST via httpx so there are no SDK version constraints.
API keys are entered by the user in Settings and stored locally only.
"""
import json
import re
import time

import httpx

ANTHROPIC_URL = "https://api.anthropic.com/v1/messages"
GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"

TIMEOUT = httpx.Timeout(180.0, connect=20.0)


class ProviderError(Exception):
    pass


def complete(provider: str, model: str, api_key: str, system: str, user: str,
             max_tokens: int = 8000, retries: int = 3) -> str:
    """Single-turn completion. Returns raw text."""
    if provider == "demo":
        return _demo_response(user)
    if not api_key:
        raise ProviderError(f"No API key configured for {provider}. Add it in Settings.")
    last_err = None
    for attempt in range(retries):
        try:
            if provider == "claude":
                return _claude(model, api_key, system, user, max_tokens)
            if provider == "gemini":
                return _gemini(model, api_key, system, user, max_tokens)
            raise ProviderError(f"Unknown provider: {provider}")
        except ProviderError as e:
            last_err = e
            msg = str(e).lower()
            transient = any(k in msg for k in ("429", "overloaded", "rate", "timeout", "503", "529", "500"))
            if transient and attempt < retries - 1:
                time.sleep(8 * (attempt + 1))
                continue
            raise
    raise last_err


def _claude(model, api_key, system, user, max_tokens):
    headers = {"x-api-key": api_key, "anthropic-version": "2023-06-01",
               "content-type": "application/json"}
    payload = {"model": model, "max_tokens": max_tokens, "system": system,
               "messages": [{"role": "user", "content": user}]}
    try:
        r = httpx.post(ANTHROPIC_URL, headers=headers, json=payload, timeout=TIMEOUT)
    except httpx.HTTPError as e:
        raise ProviderError(f"Claude request failed: {e}")
    if r.status_code != 200:
        raise ProviderError(f"Claude API error {r.status_code}: {r.text[:400]}")
    data = r.json()
    return "".join(b.get("text", "") for b in data.get("content", []) if b.get("type") == "text")


def _gemini(model, api_key, system, user, max_tokens):
    url = GEMINI_URL.format(model=model)
    payload = {
        "system_instruction": {"parts": [{"text": system}]},
        "contents": [{"role": "user", "parts": [{"text": user}]}],
        "generationConfig": {"maxOutputTokens": max_tokens, "temperature": 0.2},
    }
    try:
        r = httpx.post(url, params={"key": api_key}, json=payload, timeout=TIMEOUT)
    except httpx.HTTPError as e:
        raise ProviderError(f"Gemini request failed: {e}")
    if r.status_code != 200:
        raise ProviderError(f"Gemini API error {r.status_code}: {r.text[:400]}")
    data = r.json()
    try:
        return "".join(p.get("text", "") for p in data["candidates"][0]["content"]["parts"])
    except (KeyError, IndexError):
        raise ProviderError(f"Gemini returned no content: {json.dumps(data)[:400]}")


def test_key(provider: str, model: str, api_key: str) -> str:
    out = complete(provider, model, api_key, "You are a test.", "Reply with exactly: OK", max_tokens=1000, retries=1)
    return out.strip()[:60]


def parse_json_array(text: str):
    """Robustly pull a JSON array out of an LLM response."""
    text = text.strip()
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text, flags=re.M).strip()
    try:
        v = json.loads(text)
        return v if isinstance(v, list) else v.get("events", [])
    except Exception:
        pass
    start = text.find("[")
    if start == -1:
        return []
    depth = 0
    for i in range(start, len(text)):
        if text[i] == "[":
            depth += 1
        elif text[i] == "]":
            depth -= 1
            if depth == 0:
                try:
                    return json.loads(text[start:i + 1])
                except Exception:
                    break
    # last resort: individual objects
    events = []
    for m in re.finditer(r"\{[^{}]*\}", text, flags=re.S):
        try:
            events.append(json.loads(m.group(0)))
        except Exception:
            continue
    return events


def _demo_response(user_prompt: str):
    """Offline demo provider — produces plausible events from date patterns in the chunk."""
    events = []
    date_pat = re.compile(
        r"\b(\d{1,2}[./-]\d{1,2}[./-]\d{2,4}|\d{1,2}\s+(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\s+\d{4})\b",
        re.I)
    lines = user_prompt.split("\n")
    seen = set()
    for ln in lines:
        m = date_pat.search(ln)
        if not m or len(events) >= 6:
            continue
        d = _norm_date(m.group(1))
        key = (d, ln[:60])
        if not d or key in seen:
            continue
        seen.add(key)
        events.append({
            "date": d, "date_precision": "day",
            "title": ln.strip()[:90] or "Correspondence noted",
            "description": ln.strip()[:280],
            "event_type": "Correspondence",
            "parties": "", "source_ref": "demo extraction",
            "quote": ln.strip()[:180], "relevance": "medium", "confidence": "low",
        })
    return json.dumps(events)


def _norm_date(s):
    import datetime
    s = s.strip()
    fmts = ["%d.%m.%Y", "%d/%m/%Y", "%d-%m-%Y", "%d.%m.%y", "%d/%m/%y",
            "%d %b %Y", "%d %B %Y"]
    for f in fmts:
        try:
            return datetime.datetime.strptime(s, f).strftime("%Y-%m-%d")
        except ValueError:
            continue
    return ""
