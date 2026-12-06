"""Recording intelligence: concise Gist/Summary, Smart Titles, Vibe/Sentiment, Action Items & Safety Flags.

Follows Roshi's Ecosystem Architecture:
1. Checks Roshi's Environment MCP (`https://roshi.env.local/api/v1/models/status`) / Model Manager
   (`https://roshi.models.local/`) for any active local OpenAI-compatible LLM instance first.
   Never spawns unmanaged model runtimes directly.
2. When a local LLM is running, calls it for nuanced gist, smart title, vibe/feel, action items,
   and evidentiary/safety flags.
3. Always provides a fast, 100% local, zero-VRAM extractive + forensic analyzer fallback so
   every recording gets an instant concise gist, smart title, sentiment/vibe, key points,
   action items, and timestamped evidence/safety callouts even when no LLM is loaded.
"""

from __future__ import annotations

import datetime as dt
import json
import os
import re
import ssl
import urllib.request
from collections import Counter
from pathlib import Path
from typing import Any

from .content_tags import ANALYSIS_FILENAME, classify_recording_tags
from .jspb import format_duration
from .policy import PrivacyPolicy
from .vault import RecordingsVault

# Generic timestamp/filename titles where time is already displayed in metadata
_GENERIC_TITLE_PATTERNS = [
    re.compile(r"^(jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)\s+\d{1,2}\s+at\s+\d{1,2}:\d{2}(\s*(am|pm))?$", re.IGNORECASE),
    re.compile(r"^(mon|tue|tues|wed|thu|thur|thurs|fri|sat|sun|monday|tuesday|wednesday|thursday|friday|saturday|sunday)\s+at\s+\d{1,2}:\d{2}(\s*(am|pm))?$", re.IGNORECASE),
    re.compile(r"^\d{2,4}[-_/]\d{2}[-_/]\d{2}([\s_-]+\d{1,2}[:._-]\d{2}([:._-]\d{2})?)?$", re.IGNORECASE),
    re.compile(r"^(pxl|img|vid|aud|rec|recording|audio|voice|memo|voicemail|voice\s*mail)[-_ ]?\d[\w.-]*$", re.IGNORECASE),
    re.compile(r"^[a-z]{2,18}voicemail[-_ ]?\d[\w.-]*$", re.IGNORECASE),
    re.compile(r"^\+?\d{7,15}(_\d{8,14})?(_\d+)?(\.\w+)?$", re.IGNORECASE),
    re.compile(r"^(untitled|new recording|recording \d+|voicemail|voice mail)$", re.IGNORECASE),
    re.compile(r"^\d{4}-\d{2}-\d{2}\s+pxl_\d+[\w.-]*$", re.IGNORECASE),
]

# Patterns for date/time/extension noise embedded inside otherwise meaningful titles
_EMBEDDED_DATE_NOISE_PATTERNS = [
    # "Copy of Copy of ..."
    re.compile(r"^(?:copy\s+of\s+)+", re.IGNORECASE),
    # Trailing " - Apr 11 at 9:50 AM", " Apr 2 at 1:02 PM", " - Friday at 2:00 PM", " Saturday at 7:28 AM"
    re.compile(
        r"[\s\-–—]+(?:(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)\.?\s+\d{1,2}"
        r"|(?:mon|tue|tues|wed|thu|thur|thurs|fri|sat|sun|monday|tuesday|wednesday|thursday|friday|saturday|sunday))"
        r"\s+at\s+\d{1,2}:\d{2}(?::\d{2})?(?:\s*(?:am|pm))?(?:\s*[A-Z]{2,4})?\s*$",
        re.IGNORECASE,
    ),
    # Trailing " at 5:03 PM CST"
    re.compile(r"[\s\-–—]+at\s+\d{1,2}:\d{2}(?::\d{2})?(?:\s*(?:am|pm))?(?:\s*[A-Z]{2,4})?\s*$", re.IGNORECASE),
    # Leading "26-05-08 " or "2024-12-05 " or "2024_12_05_10-37-05 "
    re.compile(r"^(?:\d{2,4}[-_]\d{2}[-_]\d{2})(?:[\s_-]+\d{1,2}[-_:]\d{2}(?:[-_:]\d{2})?)?[\s\-–—_]+", re.IGNORECASE),
    # Embedded/trailing "_2024-12-16_18-40-17" or "_20251125_175603"
    re.compile(r"[\s_-]*\d{4}[-_]\d{2}[-_]\d{2}(?:[\s_-]+\d{2}[-_:]\d{2}(?:[-_:]\d{2})?)?", re.IGNORECASE),
    re.compile(r"[\s_-]*\d{8}[_-]\d{6}", re.IGNORECASE),
    # Audio filename extensions at end
    re.compile(r"\.(?:amr|m4a|mp3|wav|ogg|opus|aac|flac|webm|mp4)$", re.IGNORECASE),
]

_STOPWORDS = {
    "the", "and", "that", "this", "with", "from", "have", "just", "like", "know", "yeah", "okay",
    "right", "what", "when", "where", "they", "them", "their", "there", "about", "would", "could",
    "should", "going", "think", "really", "actually", "because", "something", "anything", "nothing",
    "been", "were", "will", "your", "youre", "dont", "cant", "didnt", "wasnt", "isnt", "aint",
    "its", "thats", "hes", "shes", "were", "theyre", "theres", "heres", "whats", "whos", "lets",
    "doesnt", "wont", "havent", "hasnt", "hadnt", "wouldnt", "couldnt", "shouldnt", "arent",
    "ive", "weve", "theyve", "youve", "ill", "well", "theyll", "youll", "id", "wed", "theyd",
    "mean", "said", "says", "told", "here", "then", "than", "into", "over", "some", "more",
    "very", "much", "also", "even", "only", "still", "back", "down", "make", "made", "take", "took",
    "give", "gave", "want", "need", "look", "come", "came", "good", "time", "today", "tomorrow",
    "yesterday", "hello", "hey", "hi", "bye", "thanks", "thank", "please", "sorry", "sure", "uh",
    "um", "uhh", "hmm", "mm", "mhm", "speaker", "unknown", "unidentified", "audio", "recording",
    "thing", "things", "gonna", "wanna", "gotta", "kinda", "sorta", "people", "person", "stuff",
    "kind", "literally", "monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday",
    "january", "february", "march", "april", "june", "july", "august", "september", "october",
    "november", "december",
}

_ACTION_RE = re.compile(
    r"\b(i(?:'ll| will) (?:send|call|email|text|file|check|follow up|get back|let you know|forward|schedule|look into)|"
    r"we need to|you need to|need to (?:call|file|send|email|get|follow up|document|request|schedule|contact|submit)|"
    r"please (?:send|email|call|provide|confirm|forward|file|let me know)|"
    r"follow up|call back|by (?:monday|tuesday|wednesday|thursday|friday|tomorrow|end of day|the \d+)|"
    r"make sure (?:to|we|you)|don'?t forget to|going to (?:file|submit|contact|send|call|meet))\b",
    re.IGNORECASE,
)

# High-visibility evidentiary / safety flag definitions
_FLAG_SPECS: list[dict[str, Any]] = [
    {
        "tag_id": "dv_abuse",
        "label": "Domestic Violence / Abuse",
        "severity": "high",
        "pattern": re.compile(
            r"\b(domestic\s+violence|domestic\s+abuse|protective\s+order|restraining\s+order|"
            r"order\s+of\s+protection|chok(?:e|ed|ing)|strangl(?:e|ed|ing)|bruise[ds]?|"
            r"hit\s+me|pushed\s+me|grabbed\s+me|put\s+hands\s+on|abusive|abuser|cps|child\s+protective)\b",
            re.IGNORECASE,
        ),
    },
    {
        "tag_id": "violence_threats",
        "label": "Violence / Threats / Safety",
        "severity": "high",
        "pattern": re.compile(
            r"\b(threaten(?:ed|ing|s)?|kill\s+(?:you|me|him|her)|hurt\s+(?:you|me|the\s+kids)|"
            r"assault(?:ed|ing)?|weapon|gun|knife|punch(?:ed|ing)?|slap(?:ped|ping)?|"
            r"violence|violent|scared\s+for\s+my\s+(?:life|safety)|afraid\s+of\s+(?:him|her))\b",
            re.IGNORECASE,
        ),
    },
    {
        "tag_id": "abuse_harassment",
        "label": "Abuse / Harassment / Coercion",
        "severity": "medium",
        "pattern": re.compile(
            r"\b(harass(?:ing|ment|ed)?|stalk(?:ing|ed|er)?|intimidat(?:e|ing|ion|ed)|"
            r"gaslight(?:ing|ed)?|verbal\s+abuse|emotional\s+abuse|manipulat(?:e|ing|ion)|"
            r"screaming\s+at\s+me|yelling\s+at\s+me|blackmail|extort(?:ion)?)\b",
            re.IGNORECASE,
        ),
    },
    {
        "tag_id": "civic",
        "label": "Police / Law Enforcement",
        "severity": "medium",
        "pattern": re.compile(
            r"\b(police|officer|sergeant|sgt\.?|lieutenant|lt\.?|watch\s+commander|"
            r"precinct|dispatch|mpd|hpd|sheriff|deputy|detective|911|badge\s+number|internal\s+affairs|report\s+number)\b",
            re.IGNORECASE,
        ),
    },
    {
        "tag_id": "legal",
        "label": "Court / Legal / Custody",
        "severity": "medium",
        "pattern": re.compile(
            r"\b(court|judge|attorney|lawyer|family\s+law|hearing|subpoena|deposition|"
            r"motion|filing|case\s+number|custody|visitation|affidavit|testimony|order\s+of|lawsuit|sue)\b",
            re.IGNORECASE,
        ),
    },
    {
        "tag_id": "evidence_noteworthy",
        "label": "Evidence / Admissions / Refusals",
        "severity": "medium",
        "pattern": re.compile(
            r"\b(recorded\s+line|on\s+the\s+record|for\s+the\s+record|false\s+statement|"
            r"perjury|admit(?:ted|ting|s)?|confess(?:ed|ion)?|refus(?:ed|ing|es)\s+to|"
            r"confirmed\s+(?:she|he|they)|violat(?:ed|ing|ion)\s+(?:the\s+)?(?:order|court|custody)|"
            r"evidence|exhibit|witness|blue\s+button)\b",
            re.IGNORECASE,
        ),
    },
]


def _utc_now_iso() -> str:
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def strip_title_date_noise(title: str) -> str:
    """Strip embedded date/day/time/extension noise while preserving meaningful title text."""
    s = " ".join(str(title or "").strip().split())
    for pat in _EMBEDDED_DATE_NOISE_PATTERNS:
        s = pat.sub("", s)
    # Split camelCase like "SandraVoiceMail" -> "Sandra Voicemail"
    s = re.sub(r"([a-z])VoiceMail\b", r"\1 Voicemail", s)
    s = s.replace("_", " ")
    s = re.sub(r"\s+", " ", s).strip(" -–—_.:,")
    return s


def title_has_date_noise(title: str) -> bool:
    """Return True if title is generic OR contains date/time/extension noise that should be cleaned."""
    clean = " ".join(str(title or "").strip().split())
    if is_generic_timestamp_title(clean):
        return True
    stripped = strip_title_date_noise(clean)
    return bool(stripped != clean and len(stripped) >= 2)


def is_generic_timestamp_title(title: str) -> bool:
    """Return True if `title` is just a timestamp, phone/voicemail filename, or generic placeholder."""
    clean = " ".join(str(title or "").strip().split())
    if not clean or len(clean) <= 3:
        return True
    for pat in _GENERIC_TITLE_PATTERNS:
        if pat.match(clean):
            return True
    # Also check if stripping date/time/extension leaves nothing meaningful
    stripped = strip_title_date_noise(clean)
    if not stripped or len(stripped) <= 2 or stripped.lower() in ("voicemail", "voice mail", "recording", "audio", "memo", "pxl"):
        return True
    return False


def _extract_llm_json(raw_text: str) -> dict[str, Any] | None:
    """Strip <think>...</think> blocks and markdown fences, then parse the outer JSON object."""
    text = str(raw_text or "").strip()
    if not text:
        return None
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.S | re.I).strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text, flags=re.S).strip()
    try:
        parsed = json.loads(text)
        return parsed if isinstance(parsed, dict) else None
    except Exception:
        pass
    start = text.find("{")
    end = text.rfind("}")
    if start != -1 and end > start:
        try:
            parsed = json.loads(text[start : end + 1])
            return parsed if isinstance(parsed, dict) else None
        except Exception:
            return None
    return None


def _is_non_chat_model(inst: dict[str, Any]) -> bool:
    name = " ".join(
        str(inst.get(k) or "") for k in ("display_name", "model_id", "api_model", "file_path")
    ).lower()
    return any(tok in name for tok in ("codec", "nanocodec", "magpie", "kokoro", "diarization", "parakeet", "whisper"))


_LLM_DISCOVERY_CACHE: dict[str, Any] = {"ts": 0.0, "llm": None}


def _probe_openai_endpoint(endpoint: str, timeout: float = 0.6) -> dict[str, str] | None:
    """Fast direct /v1/models check (<50ms on loopback) so we avoid 4-8s nvidia-smi status polls."""
    ep = str(endpoint or "").rstrip("/")
    if not ep:
        return None
    url = f"{ep}/v1/models" if not ep.endswith("/v1") else f"{ep}/models"
    ctx = ssl._create_unverified_context()
    opener = urllib.request.build_opener(
        urllib.request.ProxyHandler({}),
        urllib.request.HTTPSHandler(context=ctx),
    )
    try:
        with opener.open(url, timeout=timeout) as resp:
            if resp.status != 200:
                return None
            data = json.loads(resp.read().decode("utf-8"))
        models = data.get("data") or data.get("models") or []
        for m in models:
            if not isinstance(m, dict):
                continue
            mid = str(m.get("id") or m.get("name") or "").strip()
            if not mid or _is_non_chat_model({"display_name": mid}):
                continue
            disp = Path(mid).name.removesuffix(".gguf")
            return {"endpoint": ep, "model": mid, "display_name": disp}
    except Exception:
        return None
    return None


def _discover_running_local_llm() -> dict[str, str] | None:
    """Query cached endpoint / loopback llama.cpp (<50ms), then Roshi Model Manager for any running local LLM (300s TTL)."""
    import time as _time

    now = _time.monotonic()
    cached = _LLM_DISCOVERY_CACHE.get("llm")
    age = now - float(_LLM_DISCOVERY_CACHE.get("ts") or 0.0)
    if age < 300.0 and cached:
        return cached
    if age < 10.0 and cached is None and float(_LLM_DISCOVERY_CACHE.get("ts") or 0.0) > 0.0:
        return None

    # Fast path 1: re-verify previously known endpoint or default Model Manager llama.cpp port (~5ms)
    fast_eps: list[str] = []
    if isinstance(cached, dict) and cached.get("endpoint"):
        fast_eps.append(str(cached["endpoint"]))
    if "http://127.0.0.1:8080" not in fast_eps:
        fast_eps.append("http://127.0.0.1:8080")
    for ep in fast_eps:
        probed = _probe_openai_endpoint(ep, timeout=0.5)
        if probed:
            _LLM_DISCOVERY_CACHE["ts"] = now
            _LLM_DISCOVERY_CACHE["llm"] = probed
            return probed

    ctx = ssl._create_unverified_context()
    opener = urllib.request.build_opener(
        urllib.request.ProxyHandler({}),
        urllib.request.HTTPSHandler(context=ctx),
    )
    candidates: list[dict[str, str]] = []
    for url in (
        "https://roshi.models.local/api/v1/status",
        "https://roshi.env.local/api/v1/models/status",
    ):
        try:
            with opener.open(url, timeout=12.0) as resp:
                if resp.status != 200:
                    continue
                data = json.loads(resp.read().decode("utf-8"))
        except Exception:
            continue
        instances = data.get("managed_instances") or data.get("instances") or []
        for inst in instances:
            if not isinstance(inst, dict) or _is_non_chat_model(inst):
                continue
            status = str(inst.get("status") or "running").lower()
            if status in ("stopped", "error", "failed", "exited"):
                continue
            mod = str(inst.get("modality") or "").lower()
            tags = [str(t).lower() for t in (inst.get("task_tags") or [])]
            if mod in ("llm", "chat", "text") or any(t in ("llm", "chat", "summarize") for t in tags):
                ep = str(
                    inst.get("endpoint_url") or inst.get("endpoint") or inst.get("base_url") or inst.get("url") or ""
                ).rstrip("/")
                if ep:
                    candidates.append(
                        {
                            "endpoint": ep,
                            "model": str(inst.get("api_model") or inst.get("model_name") or inst.get("model_id") or inst.get("display_name") or "local"),
                            "display_name": str(inst.get("model_name") or inst.get("display_name") or inst.get("model_id") or "Local LLM"),
                        }
                    )
        if candidates:
            candidates.sort(
                key=lambda c: (
                    1 if any(k in c["display_name"].lower() for k in ("qwen3.8", "qwen3.6", "qwen3.5", "gemma-4", "27b", "31b", "35b")) else 0
                ),
                reverse=True,
            )
            _LLM_DISCOVERY_CACHE["ts"] = now
            _LLM_DISCOVERY_CACHE["llm"] = candidates[0]
            return candidates[0]
    _LLM_DISCOVERY_CACHE["ts"] = now - 50.0  # short 10s negative cache
    _LLM_DISCOVERY_CACHE["llm"] = None
    return None


def _try_local_llm_analysis(
    llm: dict[str, str],
    *,
    title: str,
    created_at: str,
    duration_display: str,
    turns_excerpt: str,
) -> dict[str, Any] | None:
    """Request strict JSON gist, smart title, sentiment, vibe, action items & safety flags from local LLM."""
    system_prompt = (
        "You are a concise, objective legal & personal audio analyst. "
        "Given a recording transcript, return ONLY valid JSON with these exact keys:\n"
        '{"suggested_title": "4-9 word relevant title (no date/time unless essential)", '
        '"gist": "2-3 crystal-clear sentences summarizing what happened", '
        '"vibe_and_feel": "1 short sentence capturing emotional tone, tension, energy, and dynamics", '
        '"sentiment": "Calm / Neutral | Warm / Positive | Tense / Frustrated | Distressed / Fearful | Hostile / Confrontational | Sad / Heavy | Mixed", '
        '"emotions": ["up to 3 short emotion tags"], '
        '"key_points": ["3-5 crisp bullet points"], '
        '"action_items": ["concrete follow-ups or commitments, empty list if none"], '
        '"noteworthy_notes": [{"category": "Domestic Violence / Abuse | Violence / Threats | Police / Law Enforcement | Court / Legal | Evidence / Admissions", "summary": "brief objective note"}]}'
    )
    user_prompt = (
        f"Current title: {title}\nDate: {created_at}\nDuration: {duration_display}\n\n"
        f"Transcript:\n{turns_excerpt[:6500]}"
    )
    payload = {
        "model": llm["model"],
        "temperature": 0.2,
        "max_tokens": 1024,
        "chat_template_kwargs": {"enable_thinking": False},
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
    }
    ep = llm["endpoint"]
    chat_url = ep if ep.endswith("/chat/completions") else (f"{ep}/v1/chat/completions" if not ep.endswith("/v1") else f"{ep}/chat/completions")
    ctx = ssl._create_unverified_context()
    opener = urllib.request.build_opener(
        urllib.request.ProxyHandler({}),
        urllib.request.HTTPSHandler(context=ctx),
    )
    req = urllib.request.Request(
        chat_url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with opener.open(req, timeout=90.0) as resp:
            body = json.loads(resp.read().decode("utf-8"))
        content = str(body["choices"][0]["message"].get("content") or "").strip()
        return _extract_llm_json(content)
    except Exception:
        return None


def _extract_named_participants(turns: list[dict[str, Any]], speakers: dict[str, Any]) -> list[str]:
    names: list[str] = []
    generic_re = re.compile(
        r"^(speaker(\s*\d+)?|d\d+|unknown(\s*speaker)?|unidentified(\s*speaker)?|caller(\s*\d+)?)$",
        re.IGNORECASE,
    )
    for sp in (speakers.values() if isinstance(speakers, dict) else []):
        s = str(sp or "").strip()
        if s and not generic_re.match(s) and s not in names:
            names.append(s)
    # Also detect self-introductions or direct address in the first 15 turns
    intro_re = re.compile(
        r"\b(?:this is|my name is|hey|hi|hello|officer|detective|sergeant|lt\.?|lieutenant|dr\.?|doctor|judge)\s+([A-Z][a-z]{2,18})\b"
    )
    for t in turns[:20]:
        txt = str(t.get("text") or "")
        for m in intro_re.finditer(txt):
            cand = m.group(1).strip()
            if cand.lower() not in _STOPWORDS and cand not in names:
                names.append(cand)
        if len(names) >= 3:
            break
    return names[:3]


def _extract_top_keywords(text: str, *, limit: int = 5) -> list[str]:
    words = re.findall(r"\b[A-Za-z][A-Za-z'-]{3,20}\b", text)
    counts: Counter[str] = Counter()
    proper_cased: dict[str, str] = {}
    for w in words:
        if "'" in w:
            # Skip English contractions/possessives so "It's" or "That's" never become title keywords
            continue
        low = w.lower().strip("-")
        if len(low) < 4 or low in _STOPWORDS:
            continue
        weight = 2 if (w[0].isupper() and not w.isupper()) else 1
        counts[low] += weight
        if w[0].isupper() and low not in proper_cased:
            proper_cased[low] = w
    out: list[str] = []
    for low, _ in counts.most_common(limit * 2):
        disp = proper_cased.get(low, low.capitalize())
        if disp not in out:
            out.append(disp)
        if len(out) >= limit:
            break
    return out


def _heuristic_analyze(
    *,
    title: str,
    turns: list[dict[str, Any]],
    speakers: dict[str, Any],
    duration_seconds: float,
    tags: list[dict[str, str]],
) -> dict[str, Any]:
    """Fast 100% local extractive gist, smart title, vibe/sentiment, action items & evidence flags."""
    full_text = " ".join(str(t.get("text") or "").strip() for t in turns if str(t.get("text") or "").strip())
    words = full_text.split()
    word_count = len(words)
    dur_str = format_duration(duration_seconds)

    tag_ids = {t["id"] for t in tags}
    tag_labels_by_cat: dict[str, list[str]] = {}
    for t in tags:
        tag_labels_by_cat.setdefault(t["category"], []).append(t["label"])

    # 1. Noteworthy Forensics & Safety Flags (with clickable timestamped quotes!)
    noteworthy_flags: list[dict[str, Any]] = []
    for spec in _FLAG_SPECS:
        evidence: list[dict[str, Any]] = []
        matched_terms: set[str] = set()
        for t in turns:
            txt = str(t.get("text") or "").strip()
            if not txt:
                continue
            hits = spec["pattern"].findall(txt)
            if hits:
                for h in hits:
                    term = h if isinstance(h, str) else next((x for x in h if x), "")
                    if term:
                        matched_terms.add(term.strip().lower())
                if len(evidence) < 3:
                    snippet = txt if len(txt) <= 180 else (txt[:177].rsplit(" ", 1)[0] + "…")
                    evidence.append(
                        {
                            "turn_index": t.get("turn_index", 0),
                            "start_ms": int(t.get("start_ms") or 0),
                            "speaker": str(t.get("speaker") or "Speaker"),
                            "quote": snippet,
                        }
                    )
        if evidence:
            noteworthy_flags.append(
                {
                    "tag_id": spec["tag_id"],
                    "label": spec["label"],
                    "severity": spec["severity"],
                    "match_count": len(matched_terms),
                    "terms": sorted(matched_terms)[:6],
                    "evidence": evidence,
                }
            )

    # 2. Sentiment, Emotions & Vibe/Feel
    emotions: list[str] = []
    for t in tags:
        if t["category"] == "emotion" and t["label"] not in emotions:
            emotions.append(t["label"])

    if "dv_abuse" in tag_ids or "violence_threats" in tag_ids or "emotion:hostile" in tag_ids:
        sentiment = "Hostile / High-Tension"
        vibe = "High-tension or confrontational exchange with safety/abuse or heated conflict indicators."
    elif "emotion:distressed" in tag_ids:
        sentiment = "Distressed / Anxious"
        vibe = "Emotionally strained and urgent — signs of fear, stress, or distress during the conversation."
    elif "emotion:frustrated" in tag_ids:
        sentiment = "Tense / Frustrated"
        vibe = "Frustrated and guarded tone — pushback, unresolved issues, or repeated requests for answers."
    elif "emotion:sad" in tag_ids:
        sentiment = "Sad / Heavy"
        vibe = "Heavy, emotional, and reflective tone."
    elif "emotion:positive" in tag_ids and "emotion:frustrated" not in tag_ids:
        sentiment = "Warm / Cooperative"
        vibe = "Cooperative, appreciative, and constructive energy."
    else:
        sentiment = "Calm / Matter-of-Fact"
        vibe = "Measured, informational conversation with steady pacing."

    if "phone_call" in tag_ids:
        vibe = vibe.rstrip(".") + " (recorded phone call)."
    elif len(turns) >= 40:
        vibe = vibe.rstrip(".") + f" ({len(turns)} back-and-forth turns over {dur_str})."

    # 3. Smart Relevant Title
    participants = _extract_named_participants(turns, speakers)
    topics = [lbl for lbl in tag_labels_by_cat.get("topic", []) if lbl not in ("20m+", "Voice Memo") and not lbl.endswith("Speakers")]
    top_safety = [f["label"] for f in noteworthy_flags if f["severity"] == "high"]
    keywords = _extract_top_keywords(full_text, limit=4)

    cleaned_existing = strip_title_date_noise(title)
    is_voicemail_prefix = bool(re.search(r"\bvoicemail\b", cleaned_existing, re.IGNORECASE))
    if not is_generic_timestamp_title(title) and not is_voicemail_prefix:
        # Preserve the meaningful title text, with any date/time/extension noise stripped cleanly!
        suggested_title = cleaned_existing or title.strip()
    else:
        lead = ""
        if is_voicemail_prefix:
            # e.g. "Sandra Voicemail" or "Voicemail"
            vm_person = re.sub(r"\bvoicemail\b", "", cleaned_existing, flags=re.IGNORECASE).strip()
            lead = f"{vm_person} Voicemail" if vm_person else "Voicemail"
        elif top_safety:
            lead = top_safety[0].split(" / ")[0]
        elif topics:
            lead = topics[0].split(" / ")[0]
        elif "phone_call" in tag_ids:
            lead = "Phone Call"
        else:
            lead = "Voice Note"

        detail_parts: list[str] = []
        if participants:
            detail_parts.append(" & ".join(participants[:2]))
        kw_filtered = [k for k in keywords if k.lower() not in {p.lower() for p in participants} and k.lower() != lead.lower()]
        if kw_filtered:
            detail_parts.append(" / ".join(kw_filtered[:2]))

        if detail_parts:
            suggested_title = f"{lead}: {' — '.join(detail_parts)}"
        elif word_count == 0:
            suggested_title = f"{lead} (No Speech Detected)"
        else:
            first_clean = re.sub(r"\s+", " ", full_text).strip().split()[:7]
            suggested_title = f"{lead}: {' '.join(first_clean).rstrip('.,;:')}"
        if len(suggested_title) > 78:
            suggested_title = suggested_title[:75].rsplit(" ", 1)[0] + "…"

    # 4. Key Points (rank substantive sentences by signal density)
    scored_turns: list[tuple[int, int, str]] = []
    for idx, t in enumerate(turns):
        txt = " ".join(str(t.get("text") or "").split())
        wc = len(txt.split())
        if wc < 7:
            continue
        score = min(wc, 35)
        for spec in _FLAG_SPECS:
            if spec["pattern"].search(txt):
                score += 25
        if _ACTION_RE.search(txt):
            score += 18
        if re.search(r"\b(\d{1,2}/\d{1,2}|\$\d+|case|number|percent|hours?|days?)\b", txt, re.IGNORECASE):
            score += 10
        spk = str(t.get("speaker") or "Speaker")
        concise = txt if len(txt) <= 170 else (txt[:167].rsplit(" ", 1)[0] + "…")
        scored_turns.append((score, idx, f"{spk}: {concise}"))

    scored_turns.sort(key=lambda item: (-item[0], item[1]))
    top_points_ordered = sorted(scored_turns[:4], key=lambda item: item[1])
    key_points = [item[2] for item in top_points_ordered]
    if not key_points and full_text:
        key_points = [full_text[:180] + ("…" if len(full_text) > 180 else "")]

    # 5. Action Items
    action_items: list[str] = []
    seen_act: set[str] = set()
    for t in turns:
        txt = " ".join(str(t.get("text") or "").split())
        if len(txt.split()) < 6:
            continue
        if _ACTION_RE.search(txt):
            snippet = txt if len(txt) <= 155 else (txt[:152].rsplit(" ", 1)[0] + "…")
            norm = snippet.lower()[:60]
            if norm not in seen_act:
                seen_act.add(norm)
                action_items.append(f"[{format_duration((t.get('start_ms') or 0) / 1000)}] {snippet}")
            if len(action_items) >= 4:
                break

    # 6. Concise 2-3 Sentence Gist
    if word_count == 0:
        gist = f"Audio recording ({dur_str}) with no spoken transcript detected yet."
    else:
        who = f"involving {', '.join(participants)}" if participants else f"with {max(1, len(speakers) if isinstance(speakers, dict) else 1)} speaker(s)"
        topic_phrase = ", ".join(topics[:3]) if topics else ("phone conversation" if "phone_call" in tag_ids else "spoken recording")
        s1 = f"{dur_str} {topic_phrase} {who} ({word_count:,} words)."
        flag_names = [f["label"] for f in noteworthy_flags[:3]]
        s2 = (
            f"Noteworthy flags detected: {', '.join(flag_names)}."
            if flag_names
            else (f"Key themes include {', '.join(keywords[:4])}." if keywords else "")
        )
        s3 = f"Overall tone is {sentiment.lower()}."
        gist = " ".join(p for p in (s1, s2, s3) if p)

    return {
        "suggested_title": suggested_title,
        "gist": gist,
        "vibe_and_feel": vibe,
        "sentiment": sentiment,
        "emotions": emotions or [sentiment],
        "key_points": key_points,
        "action_items": action_items,
        "noteworthy_flags": noteworthy_flags,
        "engine": "Local Fast Forensic Analyzer",
    }


def analyze_recording(
    vault: RecordingsVault,
    policy: PrivacyPolicy,
    recording_id: str,
    *,
    apply_smart_title_if_generic: bool = False,
    prefer_local_llm: bool = True,
) -> dict[str, Any]:
    """Generate and persist `<transcript_dir>/analysis.json` (gist, smart title, sentiment, safety flags)."""
    from .transcript_editor import _load_normalized_transcript

    raw = vault.get_recording_raw(recording_id)
    if not raw:
        raise LookupError(f"Recording {recording_id!r} not found in local vault.")
    pub = vault.get_recording(recording_id)
    if not pub:
        raise LookupError(f"Recording {recording_id!r} not found in local vault.")

    transcript = _load_normalized_transcript(vault, raw)
    turns = transcript.get("turns") or []
    plain_text = " ".join(str(t.get("text") or "") for t in turns)
    base_tags = classify_recording_tags(pub, transcript_text=plain_text, cached_analysis={})

    result = _heuristic_analyze(
        title=pub["title"],
        turns=turns,
        speakers=pub.get("speakers") or {},
        duration_seconds=float(pub.get("duration_seconds") or 0.0),
        tags=base_tags,
    )

    # Upgrade gist/title/vibe with running local LLM via Roshi Model Manager when available
    if prefer_local_llm and turns:
        llm = _discover_running_local_llm()
        if llm:
            excerpt = "\n".join(
                f"[{format_duration((t.get('start_ms') or 0) / 1000)}] {t.get('speaker', 'Speaker')}: {t.get('text', '')}"
                for t in turns[:140]
            )
            llm_out = _try_local_llm_analysis(
                llm,
                title=pub["title"],
                created_at=pub.get("created_at", ""),
                duration_display=pub.get("duration_display", ""),
                turns_excerpt=excerpt,
            )
            if llm_out:
                for key in ("suggested_title", "gist", "vibe_and_feel", "sentiment"):
                    if isinstance(llm_out.get(key), str) and llm_out[key].strip():
                        result[key] = llm_out[key].strip()
                for key in ("emotions", "key_points", "action_items"):
                    if isinstance(llm_out.get(key), list) and llm_out[key]:
                        result[key] = [str(x).strip() for x in llm_out[key] if str(x).strip()][:5]
                result["engine"] = f"Local LLM ({llm['display_name']})"

    # Redact output text through privacy policy
    result["suggested_title"] = policy.redact_text(str(result.get("suggested_title") or pub["title"]))
    result["gist"] = policy.redact_text(str(result.get("gist") or ""))
    result["vibe_and_feel"] = policy.redact_text(str(result.get("vibe_and_feel") or ""))
    result["key_points"] = [policy.redact_text(str(p)) for p in (result.get("key_points") or [])]
    result["action_items"] = [policy.redact_text(str(a)) for a in (result.get("action_items") or [])]
    for fl in result.get("noteworthy_flags") or []:
        for ev in fl.get("evidence") or []:
            ev["quote"] = policy.redact_text(str(ev.get("quote") or ""))
            ev["speaker"] = policy.redact_text(str(ev.get("speaker") or ""))

    t_dir = Path(raw["transcript_dir"]) if raw.get("transcript_dir") else None
    prev_an: dict[str, Any] = {}
    if t_dir and (t_dir / ANALYSIS_FILENAME).is_file():
        try:
            loaded = json.loads((t_dir / ANALYSIS_FILENAME).read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                prev_an = loaded
        except Exception:
            prev_an = {}

    user_modified_title = bool(prev_an.get("user_modified_title", False))
    prev_title_applied = bool(prev_an.get("title_applied", False))
    original_title = str(prev_an.get("original_title") or pub["title"])
    current_title = pub["title"]
    is_generic = title_has_date_noise(current_title)

    # Once the user modifies a title, keep it exactly as they set it forever
    if user_modified_title:
        result["suggested_title"] = current_title
        title_applied = True
        title_just_applied = False
    elif (
        apply_smart_title_if_generic
        and not prev_title_applied
        and is_generic
        and result["suggested_title"]
        and result["suggested_title"] != current_title
    ):
        vault.update_local_metadata(raw["recording_id"], title=result["suggested_title"])
        title_applied = True
        title_just_applied = True
    else:
        title_applied = prev_title_applied
        title_just_applied = False

    now = _utc_now_iso()
    saved_payload = {
        "recording_id": raw["recording_id"],
        "original_title": original_title,
        "is_generic_title": False if title_just_applied else is_generic,
        "title_applied": title_applied,
        "title_just_applied": title_just_applied,
        "user_modified_title": user_modified_title,
        "analyzed_at": now,
        **result,
    }

    if t_dir and t_dir.is_dir():
        ap = t_dir / ANALYSIS_FILENAME
        tmp = ap.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(saved_payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        os.replace(tmp, ap)

    return saved_payload


def rename_recording_title(
    vault: RecordingsVault,
    policy: PrivacyPolicy,
    recording_id: str,
    new_title: str,
) -> dict[str, Any]:
    """Update a recording's title in `vault.db` (and FTS5), preserving `original_title` in `analysis.json`."""
    cleaned = " ".join(str(new_title or "").strip().split())
    if not cleaned:
        raise ValueError("Title cannot be empty.")
    raw = vault.get_recording_raw(recording_id)
    if not raw:
        raise LookupError(f"Recording {recording_id!r} not found in vault.")
    pub = vault.get_recording(recording_id)
    if not pub:
        raise LookupError(f"Recording {recording_id!r} not found in vault.")

    old_title = str(raw.get("title") or "")
    updated = vault.update_local_metadata(raw["recording_id"], title=cleaned)

    # Persist user_modified_title=True & original_title inside analysis.json so modified titles stay permanently
    t_dir = Path(raw["transcript_dir"]) if raw.get("transcript_dir") else None
    if t_dir and t_dir.is_dir():
        try:
            ap = t_dir / ANALYSIS_FILENAME
            adata: dict[str, Any] = {}
            if ap.is_file():
                loaded = json.loads(ap.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    adata = loaded
            adata.setdefault("recording_id", raw["recording_id"])
            adata.setdefault("original_title", old_title)
            adata["suggested_title"] = cleaned
            adata["title_applied"] = True
            adata["user_modified_title"] = True
            adata["is_generic_title"] = False
            tmp = ap.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(adata, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
            os.replace(tmp, ap)
        except Exception:
            pass

    return {
        "status": "ok",
        "recording_id": raw["recording_id"],
        "previous_title": old_title,
        "title": cleaned,
        "recording": updated,
    }
