"""
explainer_pipeline.py – Track A: Raw HR Policy Email -> 4-Scene Explainer JSON.

Converts raw HR policy emails or announcements into the strict 4-scene
Remotion contract defined in explainer_schema_v3.json:
  1. hero_hook
  2. split_compare
  3. step_flow
  4. checklist_outro

Enforces allowed lucide-react icons, hex accent palette, clean_light style
tokens, exact durations (50s total), and per-field word/character limits
with an automatic LLM repair pass when needed.
"""

from __future__ import annotations

import copy
import json
import re
import sys
from pathlib import Path
from typing import Any, Callable

import requests


# ---------------------------------------------------------------------------
# Constants & Schema Tokens
# ---------------------------------------------------------------------------
OLLAMA_URL = "http://localhost:11434/api/generate"
MODEL_NAME = "llama3.2:latest"

VIDEO_DEFAULTS: dict[str, Any] = {
    "fps": 30,
    "width": 1920,
    "height": 1080,
}

STYLE_CLEAN_LIGHT: dict[str, str] = {
    "theme": "clean_light",
    "backgroundColor": "#F8FAFC",
    "surfaceColor": "#FFFFFF",
    "primaryColor": "#2563EB",
    "secondaryColor": "#0EA5E9",
    "accentColor": "#10B981",
    "textColor": "#0F172A",
    "subtextColor": "#475569",
    "fontFamily": "Inter",
    "companyWatermark": "DeptCast",
}

ALLOWED_ICONS: tuple[str, ...] = (
    "calendar-check",
    "calendar",
    "sun",
    "heart-pulse",
    "send",
    "check-circle",
    "shield-check",
    "home",
    "laptop",
    "clock",
    "users",
    "briefcase",
    "file-text",
    "bell",
    "mail",
    "alert-circle",
    "award",
    "lock",
    "help-circle",
    "sparkles",
)
ALLOWED_ICONS_SET = set(ALLOWED_ICONS)

ALLOWED_ACCENTS: tuple[str, ...] = (
    "#2563EB",
    "#10B981",
    "#F59E0B",
    "#EF4444",
)
ALLOWED_ACCENTS_SET = {c.upper() for c in ALLOWED_ACCENTS}

SCENE_SPECS: list[dict[str, Any]] = [
    {"id": 1, "type": "hero_hook", "durationInSeconds": 10},
    {"id": 2, "type": "split_compare", "durationInSeconds": 14},
    {"id": 3, "type": "step_flow", "durationInSeconds": 14},
    {"id": 4, "type": "checklist_outro", "durationInSeconds": 12},
]

# Common LLM icon hallucinations -> nearest allowed lucide-react icon
_ICON_ALIASES: dict[str, str] = {
    "check": "check-circle",
    "circle-check": "check-circle",
    "shield": "shield-check",
    "heart": "heart-pulse",
    "medical": "heart-pulse",
    "calendar-days": "calendar",
    "date": "calendar",
    "house": "home",
    "building": "briefcase",
    "office": "briefcase",
    "work": "briefcase",
    "computer": "laptop",
    "time": "clock",
    "timer": "clock",
    "team": "users",
    "people": "users",
    "document": "file-text",
    "file": "file-text",
    "policy": "file-text",
    "notification": "bell",
    "alert": "alert-circle",
    "warning": "alert-circle",
    "email": "mail",
    "message": "mail",
    "question": "help-circle",
    "help": "help-circle",
    "security": "lock",
    "star": "sparkles",
    "trophy": "award",
}


# ---------------------------------------------------------------------------
# Word / Character Helpers
# ---------------------------------------------------------------------------

def _word_count(text: str) -> int:
    """Count words consistently for short UI labels and narration."""
    return len(str(text).strip().split())


def _split_hyphen_aware_words(text: str) -> int:
    """Count words allowing hyphenated UI titles (e.g., 'Auto-Notify' -> 2)."""
    tokens = [t for t in re.split(r"[\s]+", str(text).strip()) if t]
    if len(tokens) == 1 and "-" in tokens[0]:
        return len([p for p in tokens[0].split("-") if p])
    return len(tokens)


def _spoken_word_count(text: str) -> int:
    """Count spoken words for TTS narration (splits hyphenated compounds like 'twenty-four')."""
    return len(re.findall(r"[A-Za-z0-9']+", str(text).strip()))


def _fit_narration_sentences(text: str, min_words: int, max_words: int) -> str:
    """
    If the LLM generated extra filler sentences beyond max_words, keep leading
    complete sentences that fit within [min_words, max_words] without breaking prose.
    """
    cleaned = " ".join(str(text or "").strip().split())
    if not cleaned:
        return cleaned
    wc = _spoken_word_count(cleaned)
    if wc <= max_words:
        return cleaned

    sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+", cleaned) if s.strip()]
    kept: list[str] = []
    for sent in sentences:
        candidate = " ".join(kept + [sent])
        if _spoken_word_count(candidate) <= max_words:
            kept.append(sent)
        else:
            break

    # If keeping complete sentences cuts inside a numbered list (e.g. '... 1.'), skip partial list
    kept = [s for s in kept if not re.search(r"(?:^|\s)\d+\.$", s)]

    if kept and _spoken_word_count(" ".join(kept)) >= min_words:
        return " ".join(kept)

    # If keeping complete sentences is still under min_words, trim the next
    # sentence cleanly at a clause boundary (comma / semicolon / 'and' / 'so')
    next_idx = len(kept)
    if next_idx < len(sentences):
        clause_parts = [
            p.strip()
            for p in re.split(r"[;,]\s+|\s+(?:and|so)\s+", sentences[next_idx])
            if p.strip()
        ]
        if clause_parts:
            candidate_prefix = " ".join(kept + [clause_parts[0]]).rstrip(".,;:") + "."
            c_wc = _spoken_word_count(candidate_prefix)
            if min_words <= c_wc <= max_words:
                return candidate_prefix

    # Last resort: strip redundant conversational filler phrases if slightly over max_words
    trimmed = cleaned
    for filler_pat in (
        r"\bplease note that\s+",
        r"\bnote that\s+",
        r"\bkeep in mind that\s+",
        r"\bmake sure that\s+",
        r"\bin order to\b",
        r"\bupon return\b",
    ):
        if _spoken_word_count(trimmed) <= max_words:
            break
        trial = re.sub(filler_pat, "", trimmed, flags=re.IGNORECASE)
        trial = " ".join(trial.split()).replace(" .", ".")
        if _spoken_word_count(trial) >= min_words:
            trimmed = trial

    return trimmed


def _compact_ui_phrase(
    text: str,
    min_words: int,
    max_words: int,
    max_chars: int,
) -> str:
    """
    Last-resort non-destructive compaction for short UI strings that remain
    1-2 words over limit after LLM repair (removes safe filler words/phrases
    while preserving core meaning and staying >= min_words).
    """
    cleaned = " ".join(str(text or "").strip().split())
    if not cleaned:
        return cleaned
    if _word_count(cleaned) <= max_words and len(cleaned) <= max_chars:
        return cleaned

    # If the LLM wrote a multi-clause sentence or "Intro: ..." prefix, pick the best clause
    if ":" in cleaned:
        after_colon = cleaned.split(":", 1)[1].strip(" .;,:")
        if after_colon and _word_count(after_colon) >= min_words:
            cleaned_tail = after_colon[0].upper() + after_colon[1:] if after_colon[0].islower() else after_colon
            if _word_count(cleaned_tail) <= max_words and len(cleaned_tail) <= max_chars:
                return cleaned_tail
            cleaned = cleaned_tail

    clauses = [c.strip(" .;,:") for c in re.split(r"[.;]\s+|,\s+(?:but|and|so|while|or)\s+|,\s+", cleaned) if c.strip()]
    candidate = cleaned
    if clauses and _word_count(clauses[0]) >= min_words:
        candidate = clauses[0]
    elif len(clauses) >= 2 and _word_count(f"{clauses[0]}, {clauses[1]}") >= min_words:
        candidate = f"{clauses[0]}, {clauses[1]}"

    fillers = (
        r"\bin order to\b",
        r"\bto ensure\b",
        r"\bat least\b",
        r"\bmake sure to\b",
        r"\bplease\b",
        r"\bsimply\b",
        r"\bjust\b",
        r"\bsmooth\b",
        r"\bseamless\b",
        r"\byour\b",
        r"\bthe\b",
        r"\ball\b",
    )
    for pat in fillers:
        if _word_count(candidate) <= max_words and len(candidate) <= max_chars:
            break
        trial = re.sub(pat, "", candidate, count=1, flags=re.IGNORECASE)
        trial = " ".join(trial.split()).strip(" ,;:-")
        if trial and _word_count(trial) >= min_words:
            if candidate[0].isupper() and trial[0].islower():
                trial = trial[0].upper() + trial[1:]
            candidate = trial

    # If still over max_chars while word count is valid, substitute shorter synonyms
    if len(candidate) > max_chars:
        short_swaps = (
            (r"\bnotifications?\b", "alert"),
            (r"\bautomatically\b", "auto"),
            (r"\binformation\b", "details"),
            (r"\bapplication\b", "request"),
            (r"\breceiving\b", "getting"),
            (r"\breceives\b", "gets"),
            (r"\ballow for up to\b", "allow"),
            (r"\bfor up to\b", "up to"),
            (r"\bworkdays\b", "days"),
            (r"\bworkweek\b", "week"),
        )
        for pat, repl in short_swaps:
            if len(candidate) <= max_chars:
                break
            candidate = re.sub(pat, repl, candidate, flags=re.IGNORECASE)

    # Trim trailing subordinate/prepositional tail if still over word or char limit
    if _word_count(candidate) > max_words or len(candidate) > max_chars:
        for sep_pat in (
            r"\s+and\s+[^,]+$",
            r"\s+with\s+[^,]+$",
            r"\s+upon\s+[^,]+$",
            r"\s+before\s+[^,]+$",
            r"\s+after\s+[^,]+$",
            r"\s+during\s+[^,]+$",
            r"\s+when\s+[^,]+$",
            r"\s+to\s+ensure\s+[^,]+$",
            r"\s+per\s+week$",
            r"\s+for\s+team\s+[^,]+$",
        ):
            trimmed = re.sub(sep_pat, "", candidate, flags=re.IGNORECASE).strip(" ,;:-")
            if trimmed and _word_count(trimmed) >= min_words:
                candidate = trimmed
                if _word_count(candidate) <= max_words and len(candidate) <= max_chars:
                    break

    return candidate


def _normalize_icon(icon_name: Any, fallback: str = "sparkles") -> str:
    """Map icon names onto the allowed lucide-react icon whitelist."""
    raw = str(icon_name or "").strip().lower().replace("_", "-")
    if raw in ALLOWED_ICONS_SET:
        return raw
    if raw in _ICON_ALIASES:
        return _ICON_ALIASES[raw]
    for allowed in ALLOWED_ICONS:
        if allowed in raw or raw in allowed:
            return allowed
    return fallback


def _normalize_accent(accent: Any, fallback: str = "#2563EB") -> str:
    """Ensure accent hex color belongs to the Track B palette."""
    raw = str(accent or "").strip().upper()
    if raw in ALLOWED_ACCENTS_SET:
        return raw
    return fallback


# ---------------------------------------------------------------------------
# Prompt Builders
# ---------------------------------------------------------------------------

def build_explainer_prompt(raw_email_text: str) -> str:
    """
    Build the Ollama prompt that converts a raw HR policy email into the
    exact 4-scene explainer_schema_v3 JSON contract.
    """
    icons_csv = ", ".join(ALLOWED_ICONS)
    accents_csv = ", ".join(ALLOWED_ACCENTS)

    return f"""You are an HR communications scriptwriter and infographic designer.
Convert the raw HR policy email below into a crisp, friendly, conversational 4-scene animated explainer video JSON (50 seconds total, zero corporate jargon).

=== RAW HR EMAIL / POLICY TEXT ===
{raw_email_text.strip()}

=== ALLOWED ICONS (use ONLY exact kebab-case strings from this list) ===
{icons_csv}

=== ALLOWED ACCENT HEX COLORS (for Scene 2 left/right) ===
{accents_csv}

=== STRICT PER-FIELD WORD & CHARACTER LIMITS ===
- video.title: 3-6 words (max 42 chars). video.duration MUST be 50.
- Scene 1 (id=1, type="hero_hook", durationInSeconds=10):
  - badge: 2-3 words (max 20 chars), e.g. "POLICY UPDATE"
  - headline: 3-6 words (max 40 chars)
  - tagline: 4-8 words (max 55 chars)
  - icon: 1 allowed icon
  - narration: 15-25 words (~8-10s conversational voiceover)
- Scene 2 (id=2, type="split_compare", durationInSeconds=14):
  - headline: 3-6 words (max 42 chars)
  - left & right objects, each with:
    - label: 2-3 words (max 22 chars)
    - stat: 2-4 words (max 22 chars), e.g. "3 Days Notice"
    - subtext: 4-7 words (max 45 chars)
    - icon: 1 allowed icon
    - accent: 1 allowed hex color
  - narration: 25-40 words (~12-14s conversational voiceover)
- Scene 3 (id=3, type="step_flow", durationInSeconds=14):
  - headline: 3-6 words (max 42 chars)
  - steps: EXACTLY 3 objects with step=1, 2, 3, each with:
    - title: 2-3 words (max 20 chars)
    - subtext: 3-5 words (max 32 chars)
    - icon: 1 allowed icon
  - narration: 25-40 words (~12-14s conversational voiceover)
- Scene 4 (id=4, type="checklist_outro", durationInSeconds=12):
  - headline: 3-6 words (max 42 chars)
  - items: EXACTLY 3 strings, each 5-9 words (max 55 chars)
  - cta_text: 4-8 words (max 48 chars)
  - icon: 1 allowed icon
  - narration: 25-35 words (~10-12s conversational voiceover)

=== RULES ===
1. Base EVERY rule, number, day count, channel, and step strictly on the raw email above. Do NOT invent policy rules, payouts, or channels not present in the email.
2. Keep on-screen text ultra-concise (strictly obey max chars and word counts). Every checklist item MUST be distinct (no duplicate bullets).
3. Do NOT write "Step 1", "Step 2", or "Step 3" as step titles — write descriptive 2-3 word action titles grounded in the email. Use 3 DIFFERENT icons for the 3 steps.
4. Write narration naturally for Edge-TTS voiceover as EXACTLY 2 conversational sentences aiming for the midpoint of each word range (spell out numbers/symbols like "three days", "ten to four", "and" instead of "&", and "the HR help channel" instead of "#hr-help"; no markdown, no bullets, no incomplete "If..." fragments).
5. Keep each scene strictly on-topic and cover EVERY visible card/step in narration:
   - Scene 1 (hero_hook): High-level announcement and benefit ONLY (save specific notice-day rules and steps for later scenes).
   - Scene 2 (split_compare): Put the category/track name in label (NEVER put day counts in label — put numbers/rules in stat). Only headline "Old vs New" if the email compares old vs new; otherwise contrast the two tracks. Narration MUST explicitly cover BOTH the left card AND the right card.
   - Scene 3 (step_flow): Headline introduces the 3-step process; each step.subtext MUST provide a distinct detail (NEVER repeat step.title); narration walks through ALL 3 steps (Step 1, Step 2, AND Step 3) in order.
   - Scene 4 (checklist_outro): Each item MUST be a complete actionable rule (never a dangling question like "Need a special exception").
6. Return ONLY valid JSON matching this exact structure (replace every <...> placeholder with grounded content from the RAW HR EMAIL above):

{{
  "video": {{
    "title": "<3-5 words, max 42 chars>",
    "duration": 50,
    "fps": 30,
    "width": 1920,
    "height": 1080
  }},
  "style": {json.dumps(STYLE_CLEAN_LIGHT)},
  "scenes": [
    {{
      "id": 1,
      "type": "hero_hook",
      "durationInSeconds": 10,
      "badge": "<2 words uppercase, max 20 chars>",
      "headline": "<3-5 words, max 40 chars>",
      "tagline": "<5-7 words, max 55 chars>",
      "icon": "<1 allowed icon>",
      "narration": "<18-22 words, 2 short conversational sentences>"
    }},
    {{
      "id": 2,
      "type": "split_compare",
      "durationInSeconds": 14,
      "headline": "<4-5 words, max 42 chars>",
      "left": {{
        "label": "<2-3 words, max 22 chars>",
        "stat": "<2-3 words, max 22 chars>",
        "subtext": "<5-6 words, max 45 chars>",
        "icon": "<1 allowed icon>",
        "accent": "#2563EB"
      }},
      "right": {{
        "label": "<2-3 words, max 22 chars>",
        "stat": "<2-3 words, max 22 chars>",
        "subtext": "<5-6 words, max 45 chars>",
        "icon": "<1 allowed icon>",
        "accent": "#10B981"
      }},
      "narration": "<29-35 words, 2 conversational sentences comparing left and right>"
    }},
    {{
      "id": 3,
      "type": "step_flow",
      "durationInSeconds": 14,
      "headline": "<4-5 words, max 42 chars>",
      "steps": [
        {{"step": 1, "title": "<2-3 words, max 20 chars>", "subtext": "<3-4 words, max 32 chars>", "icon": "<1 allowed icon>"}},
        {{"step": 2, "title": "<2-3 words, max 20 chars>", "subtext": "<3-4 words, max 32 chars>", "icon": "<1 allowed icon>"}},
        {{"step": 3, "title": "<2-3 words, max 20 chars>", "subtext": "<3-4 words, max 32 chars>", "icon": "<1 allowed icon>"}}
      ],
      "narration": "<29-35 words, 2 conversational sentences walking through the 3 steps>"
    }},
    {{
      "id": 4,
      "type": "checklist_outro",
      "durationInSeconds": 12,
      "headline": "<4-5 words, max 42 chars>",
      "items": [
        "<6-8 words, max 55 chars>",
        "<6-8 words, max 55 chars>",
        "<6-8 words, max 55 chars>"
      ],
      "cta_text": "<5-7 words, max 48 chars>",
      "icon": "<1 allowed icon>",
      "narration": "<28-32 words, 2 conversational sentences recapping the 3 rules>"
    }}
  ]
}}

Return ONLY valid JSON with no markdown or commentary."""


def _get_field_spec_map() -> dict[str, dict[str, Any]]:
    """Per-field word/char bounds for targeted JSON patch repairs."""
    return {
        "scenes[0].badge": {"min_w": 2, "max_w": 3, "max_c": 20, "hint": "short uppercase tag like POLICY UPDATE"},
        "scenes[0].headline": {"min_w": 3, "max_w": 6, "max_c": 40, "hint": "concise title"},
        "scenes[0].tagline": {"min_w": 4, "max_w": 8, "max_c": 55, "hint": "short benefit subtitle"},
        "scenes[0].narration": {"min_w": 15, "max_w": 25, "max_c": 300, "hint": "2 short conversational sentences"},
        "scenes[1].headline": {"min_w": 3, "max_w": 6, "max_c": 42, "hint": "short title contrasting the two options"},
        "scenes[1].left.label": {"min_w": 2, "max_w": 3, "max_c": 22, "hint": "first category name, distinct from stat"},
        "scenes[1].left.stat": {"min_w": 2, "max_w": 4, "max_c": 22, "hint": "key number/rule from email, distinct from label"},
        "scenes[1].left.subtext": {"min_w": 4, "max_w": 7, "max_c": 45, "hint": "specific policy detail for this option"},
        "scenes[1].right.label": {"min_w": 2, "max_w": 3, "max_c": 22, "hint": "second category name, distinct from stat"},
        "scenes[1].right.stat": {"min_w": 2, "max_w": 4, "max_c": 22, "hint": "key number/rule from email, distinct from label"},
        "scenes[1].right.subtext": {"min_w": 4, "max_w": 7, "max_c": 45, "hint": "specific policy detail for this option"},
        "scenes[1].narration": {"min_w": 25, "max_w": 40, "max_c": 450, "hint": "2 conversational sentences comparing both tracks"},
        "scenes[2].headline": {"min_w": 3, "max_w": 6, "max_c": 42, "hint": "short title introducing the 3 steps"},
        "scenes[2].steps[0].title": {"min_w": 2, "max_w": 3, "max_c": 20, "hint": "2-3 word action verb title"},
        "scenes[2].steps[0].subtext": {"min_w": 3, "max_w": 5, "max_c": 32, "hint": "3-4 word micro-phrase, strictly <= 32 chars"},
        "scenes[2].steps[1].title": {"min_w": 2, "max_w": 3, "max_c": 20, "hint": "2-3 word action verb title"},
        "scenes[2].steps[1].subtext": {"min_w": 3, "max_w": 5, "max_c": 32, "hint": "3-4 word micro-phrase, strictly <= 32 chars"},
        "scenes[2].steps[2].title": {"min_w": 2, "max_w": 3, "max_c": 20, "hint": "2-3 word action verb title"},
        "scenes[2].steps[2].subtext": {"min_w": 3, "max_w": 5, "max_c": 32, "hint": "3-4 word micro-phrase, strictly <= 32 chars"},
        "scenes[2].narration": {"min_w": 25, "max_w": 40, "max_c": 450, "hint": "2 conversational sentences walking through the 3 steps"},
        "scenes[3].headline": {"min_w": 3, "max_w": 6, "max_c": 42, "hint": "short title introducing the 3 key rules"},
        "scenes[3].items[0]": {"min_w": 5, "max_w": 9, "max_c": 55, "hint": "concise rule bullet"},
        "scenes[3].items[1]": {"min_w": 5, "max_w": 9, "max_c": 55, "hint": "concise rule bullet"},
        "scenes[3].items[2]": {"min_w": 5, "max_w": 9, "max_c": 55, "hint": "concise rule bullet"},
        "scenes[3].cta_text": {"min_w": 4, "max_w": 8, "max_c": 48, "hint": "help channel CTA from email"},
        "scenes[3].narration": {"min_w": 25, "max_w": 35, "max_c": 420, "hint": "2 conversational sentences recapping the 3 rules"},
    }


def _extract_error_keys(errors: list[str]) -> list[str]:
    """Extract canonical dot/index field paths from validation error messages."""
    keys: list[str] = []
    for err in errors:
        cleaned = re.sub(r"\s*\([^)]+\)", "", err)
        match = re.match(r"^(scenes\[\d+\](?:\.[a-zA-Z0-9_\[\]]+)+)", cleaned)
        if match:
            key = match.group(1)
            if key not in keys:
                keys.append(key)
    return keys


def _get_nested(data: dict[str, Any], path: str) -> Any:
    """Read a field like 'scenes[2].steps[1].subtext' from nested dicts/lists."""
    cur: Any = data
    for part in re.findall(r"[a-zA-Z0-9_]+|\[\d+\]", path):
        if part.startswith("["):
            cur = cur[int(part[1:-1])]
        else:
            cur = cur.get(part) if isinstance(cur, dict) else None
        if cur is None:
            return None
    return cur


def _set_nested(data: dict[str, Any], path: str, value: Any) -> None:
    """Write a value to a field like 'scenes[2].steps[1].subtext'."""
    parts = re.findall(r"[a-zA-Z0-9_]+|\[\d+\]", path)
    cur: Any = data
    for part in parts[:-1]:
        if part.startswith("["):
            cur = cur[int(part[1:-1])]
        else:
            cur = cur[part]
    last = parts[-1]
    if last.startswith("["):
        cur[int(last[1:-1])] = value
    else:
        cur[last] = value


def build_repair_prompt(
    raw_email_text: str,
    current_json: dict[str, Any],
    errors: list[str],
) -> str:
    """Build a compact JSON-patch prompt targeting ONLY the failing fields."""
    spec_map = _get_field_spec_map()
    error_keys = _extract_error_keys(errors)
    targets = []
    for k in error_keys:
        cur_val = _get_nested(current_json, k)
        cur_str = str(cur_val or "")
        cur_chars = len(cur_str)
        cur_words = _spoken_word_count(cur_str) if k.endswith(".narration") else _word_count(cur_str)
        spec = spec_map.get(k)
        if spec:
            mid_w = (spec["min_w"] + spec["max_w"]) // 2
            relevant_errs = [e for e in errors if k in e]
            context_note = ""
            if k.startswith("scenes[1].left."):
                lbl = _get_nested(current_json, "scenes[1].left.label")
                context_note = f" (describe the '{lbl}' option from the email)"
            elif k.startswith("scenes[1].right."):
                lbl = _get_nested(current_json, "scenes[1].right.label")
                l_stat = _get_nested(current_json, "scenes[1].left.stat")
                context_note = f" (describe the '{lbl}' option, distinct from '{l_stat}')"
            elif k == "scenes[1].narration":
                l_lbl = _get_nested(current_json, "scenes[1].left.label")
                l_stat = _get_nested(current_json, "scenes[1].left.stat")
                r_lbl = _get_nested(current_json, "scenes[1].right.label")
                r_stat = _get_nested(current_json, "scenes[1].right.stat")
                context_note = f" (must explicitly cover BOTH '{l_lbl}: {l_stat}' AND '{r_lbl}: {r_stat}')"
            elif k == "scenes[2].narration":
                steps_txt = "; ".join(
                    f"{s.get('step')}. {s.get('title')} ({s.get('subtext')})"
                    for s in _get_nested(current_json, "scenes[2].steps") or []
                    if isinstance(s, dict)
                )
                context_note = f" (narrate ALL 3 steps naturally without numbering: {steps_txt})"
            elif re.match(r"^scenes\[2\]\.steps\[\d+\]\.subtext$", k):
                st_idx = int(re.findall(r"\d+", k)[1])
                st_title = _get_nested(current_json, f"scenes[2].steps[{st_idx}].title")
                context_note = f" (give a distinct detail/channel/timing for '{st_title}' — do NOT repeat '{st_title}')"

            if any("generic" in e or "duplicates" in e or "repetitive" in e or "dangling" in e or "aligned" in e or "cover" in e for e in relevant_errs):
                action = (
                    f"REWRITE cleanly ({'; '.join(relevant_errs)}) — "
                    f"aim for {mid_w} words (range {spec['min_w']}-{spec['max_w']}, max {spec['max_c']} chars){context_note}"
                )
            elif cur_words < spec["min_w"]:
                if k.endswith(".narration"):
                    extra_rule = " Add a second conversational sentence from the email."
                elif ".items[" in k:
                    extra_rule = " Expand to 6-7 words by adding the channel, timing, or detail from the email."
                elif ".subtext" in k:
                    extra_rule = " Expand to 5-6 words explaining when or how this applies (do not repeat the label)."
                else:
                    extra_rule = f" Must have AT LEAST {spec['min_w']} space-separated words."
                action = (
                    f"TOO SHORT ({cur_words} words) — ADD {max(3, mid_w - cur_words)} words "
                    f"(aim for {mid_w} words, range {spec['min_w']}-{spec['max_w']}, max {spec['max_c']} chars).{extra_rule}{context_note}"
                )
            else:
                action = (
                    f"TOO LONG — SHORTEN to {mid_w} words "
                    f"(range {spec['min_w']}-{spec['max_w']}, STRICTLY under {spec['max_c']} chars){context_note}"
                )
            hint = spec["hint"]
        else:
            action = "follow schema rules"
            hint = ""

        targets.append(
            f'- "{k}": current={json.dumps(cur_val)} ({cur_words} words, {cur_chars} chars)\n'
            f'  FIX: {action}. ({hint})'
        )

    targets_block = "\n".join(targets) if targets else "\n".join(f"- {e}" for e in errors)
    return f"""Rewrite ONLY the failing fields below using real content from the HR email (NEVER output placeholder words like "target" or "...").
For short UI fields (label, stat, subtext, title, items, cta_text), write a CRISP UI PHRASE — NOT a full multi-clause sentence.
Return ONLY a flat JSON object mapping each exact field key to its corrected string value.

=== FIELDS TO FIX ===
{targets_block}

=== SOURCE HR EMAIL ===
{raw_email_text.strip()}

Return ONLY the flat JSON patch object."""


# ---------------------------------------------------------------------------
# Normalization & Validation
# ---------------------------------------------------------------------------

def _clean_narration_for_tts(text: Any) -> str:
    """Normalize narration for Edge-TTS: spell out #channels and '&', ensure punctuation."""
    s = " ".join(str(text or "").strip().split())
    if not s:
        return s
    s = re.sub(
        r"#([A-Za-z0-9_-]+)",
        lambda m: f"the {m.group(1).replace('-', ' ').replace('_', ' ')} channel",
        s,
    )
    s = re.sub(r"\s*&\s*", " and ", s)
    s = " ".join(s.split())
    if s and s[-1] not in ".!?":
        s += "."
    return s


def normalize_explainer_payload(raw_data: dict[str, Any]) -> dict[str, Any]:
    """
    Canonicalize fixed style/video tokens, scene ids/types/durations,
    allowed icons, and hex accents, and strip any stray LLM-hallucinated keys.
    """
    data = copy.deepcopy(raw_data)

    video = data.get("video") if isinstance(data.get("video"), dict) else {}
    out_video = {
        "title": str(video.get("title") or "HR Policy Update").strip(),
        "duration": 50,
        "fps": VIDEO_DEFAULTS["fps"],
        "width": VIDEO_DEFAULTS["width"],
        "height": VIDEO_DEFAULTS["height"],
    }

    raw_scenes = data.get("scenes") if isinstance(data.get("scenes"), list) else []
    by_type = {
        s.get("type"): s for s in raw_scenes if isinstance(s, dict) and s.get("type")
    }

    normalized_scenes: list[dict[str, Any]] = []
    for idx, spec in enumerate(SCENE_SPECS):
        stype = spec["type"]
        src = by_type.get(stype)
        if src is None and idx < len(raw_scenes) and isinstance(raw_scenes[idx], dict):
            src = raw_scenes[idx]
        src = dict(src) if src else {}

        if stype == "hero_hook":
            narration = _clean_narration_for_tts(
                _fit_narration_sentences(src.get("narration", ""), 15, 25)
            )
            normalized_scenes.append({
                "id": spec["id"],
                "type": stype,
                "durationInSeconds": spec["durationInSeconds"],
                "badge": str(src.get("badge") or "").strip(),
                "headline": str(src.get("headline") or "").strip(),
                "tagline": str(src.get("tagline") or "").strip(),
                "icon": _normalize_icon(src.get("icon"), fallback="sparkles"),
                "narration": narration,
            })

        elif stype == "split_compare":
            sides: dict[str, dict[str, str]] = {}
            for side_key, def_icon, def_acc in (
                ("left", "home", "#2563EB"),
                ("right", "briefcase", "#10B981"),
            ):
                raw_side = src.get(side_key) if isinstance(src.get(side_key), dict) else {}
                sides[side_key] = {
                    "label": str(raw_side.get("label") or "").strip(),
                    "stat": str(raw_side.get("stat") or "").strip(),
                    "subtext": str(raw_side.get("subtext") or "").strip(),
                    "icon": _normalize_icon(raw_side.get("icon"), fallback=def_icon),
                    "accent": _normalize_accent(raw_side.get("accent"), fallback=def_acc),
                }
            raw_narration = _clean_narration_for_tts(src.get("narration", ""))
            fitted_narration = _clean_narration_for_tts(
                _fit_narration_sentences(raw_narration, 25, 40)
            )
            # Never clip a sentence if doing so drops left or right card coverage
            raw_missing = _split_compare_missing_sides(sides["left"], sides["right"], raw_narration)
            fit_missing = _split_compare_missing_sides(sides["left"], sides["right"], fitted_narration)
            narration = fitted_narration if set(fit_missing).issubset(set(raw_missing)) else raw_narration
            normalized_scenes.append({
                "id": spec["id"],
                "type": stype,
                "durationInSeconds": spec["durationInSeconds"],
                "headline": str(src.get("headline") or "").strip(),
                "left": sides["left"],
                "right": sides["right"],
                "narration": narration,
            })

        elif stype == "step_flow":
            raw_steps = src.get("steps") if isinstance(src.get("steps"), list) else []
            default_step_icons = ("calendar", "send", "check-circle")
            norm_steps = []
            for s_idx in range(3):
                step_obj = (
                    raw_steps[s_idx]
                    if s_idx < len(raw_steps) and isinstance(raw_steps[s_idx], dict)
                    else {}
                )
                norm_steps.append({
                    "step": s_idx + 1,
                    "title": str(step_obj.get("title") or "").strip(),
                    "subtext": str(step_obj.get("subtext") or "").strip(),
                    "icon": _normalize_icon(
                        step_obj.get("icon"), fallback=default_step_icons[s_idx]
                    ),
                })
            # Avoid 3 identical icons across step cards
            if len({st["icon"] for st in norm_steps}) == 1:
                for s_idx, fallback_icon in enumerate(default_step_icons):
                    norm_steps[s_idx]["icon"] = fallback_icon

            raw_narration = _clean_narration_for_tts(src.get("narration", ""))
            fitted_narration = _clean_narration_for_tts(
                _fit_narration_sentences(raw_narration, 25, 40)
            )
            # Never clip a sentence if doing so drops Step 1, 2, or 3 coverage
            raw_missing = _step_flow_missing_steps(norm_steps, raw_narration)
            fit_missing = _step_flow_missing_steps(norm_steps, fitted_narration)
            narration = fitted_narration if set(fit_missing).issubset(set(raw_missing)) else raw_narration
            normalized_scenes.append({
                "id": spec["id"],
                "type": stype,
                "durationInSeconds": spec["durationInSeconds"],
                "headline": str(src.get("headline") or "").strip(),
                "steps": norm_steps,
                "narration": narration,
            })

        elif stype == "checklist_outro":
            items = src.get("items") if isinstance(src.get("items"), list) else []
            narration = _clean_narration_for_tts(
                _fit_narration_sentences(src.get("narration", ""), 25, 35)
            )
            normalized_scenes.append({
                "id": spec["id"],
                "type": stype,
                "durationInSeconds": spec["durationInSeconds"],
                "headline": str(src.get("headline") or "").strip(),
                "items": [str(it).strip() for it in items[:3]],
                "cta_text": str(src.get("cta_text") or "").strip(),
                "icon": _normalize_icon(src.get("icon"), fallback="shield-check"),
                "narration": narration,
            })

    return {
        "video": out_video,
        "style": dict(STYLE_CLEAN_LIGHT),
        "scenes": normalized_scenes,
    }


def _has_repetitive_sentences(text: str) -> bool:
    """Detect duplicate or near-duplicate sentences within a narration block."""
    sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+", str(text).strip()) if s.strip()]
    if len(sentences) < 2:
        return False
    norm_sets: list[set[str]] = []
    for s in sentences:
        words = set(re.findall(r"[a-z0-9']+", s.lower()))
        if not words:
            continue
        for prev in norm_sets:
            union = prev | words
            if union and (len(prev & words) / len(union)) >= 0.75:
                return True
        norm_sets.append(words)
    return False


def _is_generic_step_title(title: Any) -> bool:
    """Reject placeholder step titles such as 'Step 1', 'Step 2:', etc."""
    s = str(title or "").strip().lower()
    return bool(re.match(r"^step\s*\d+[:.\-]?$", s))


_DANGLING_STARTERS = ("if ", "when ", "because ", "although ", "unless ", "since ")
_STOPWORDS = {
    "the", "and", "for", "with", "your", "you", "into", "from", "this", "that",
    "are", "get", "gets", "set", "use", "via", "now", "our", "all", "any",
}


def _has_dangling_fragment(text: Any) -> bool:
    """Detect incomplete single-clause subordinate sentences or trailing list markers."""
    raw = str(text or "").strip()
    if re.search(r"(?:^|\s)\d+\.$", raw):
        return True
    sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+", raw) if s.strip()]
    for sent in sentences:
        low = sent.lower()
        if any(low.startswith(prefix) for prefix in _DANGLING_STARTERS) and "," not in sent:
            return True
    return False


def _is_dangling_checklist_item(item: Any) -> bool:
    """Reject checklist bullets phrased as incomplete questions/conditions without an action."""
    s = str(item or "").strip()
    low = s.lower()
    if s.endswith("?"):
        return True
    if re.match(r"^(?:need|want|looking|if you|when you)\b", low):
        return True
    return False


_STEM_SYNONYMS: dict[str, set[str]] = {
    "wfh": {"wfh", "home", "remo"},
    "home": {"home", "wfh", "remo"},
    "remo": {"remo", "wfh", "home"},
    "noti": {"noti", "aler", "ping"},
    "ping": {"ping", "mess", "noti", "aler"},
    "appr": {"appr", "sign", "conf"},
    "bala": {"bala", "leav", "upda"},
    "day": {"day", "days", "same"},
    "pick": {"pick", "choo", "sele"},
    "choo": {"choo", "pick", "sele"},
    "sele": {"sele", "pick", "choo"},
}


def _extract_stems(text: str) -> set[str]:
    """Extract normalized 4-char content stems from text, excluding stopwords."""
    words = [
        w for w in re.findall(r"[a-z0-9']+", str(text or "").lower())
        if len(w) >= 3 and w not in _STOPWORDS
    ]
    stems: set[str] = set()
    for w in words:
        s = w[:4]
        stems.add(s)
        if s in _STEM_SYNONYMS:
            stems.update(_STEM_SYNONYMS[s])
    return stems


def _is_step_title_subtext_duplicate(title: Any, subtext: Any) -> bool:
    """Detect when a step's subtext merely repeats its title without adding info."""
    t_raw = str(title or "").strip().lower()
    s_raw = str(subtext or "").strip().lower()
    if not t_raw or not s_raw:
        return False
    if t_raw == s_raw:
        return True
    t_stems = _extract_stems(t_raw)
    s_stems = _extract_stems(s_raw)
    if not t_stems or not s_stems:
        return False
    if s_stems.issubset(t_stems):
        return True
    union = t_stems | s_stems
    return (len(t_stems & s_stems) / len(union)) >= 0.75


def _split_compare_missing_sides(
    left: dict[str, Any],
    right: dict[str, Any],
    narration: Any,
) -> list[str]:
    """Return which side(s) ('left', 'right') are missing from split_compare narration."""
    nar_stems = _extract_stems(str(narration or ""))
    if not nar_stems:
        return ["left", "right"]

    generic_compare_stems = {"days", "noti", "week", "hour", "leav", "work", "time"}
    missing: list[str] = []
    for side_key, side_obj in (("left", left), ("right", right)):
        if not isinstance(side_obj, dict):
            missing.append(side_key)
            continue
        side_text = f"{side_obj.get('label', '')} {side_obj.get('stat', '')} {side_obj.get('subtext', '')}"
        side_stems = _extract_stems(side_text) - generic_compare_stems
        if not side_stems:
            side_stems = _extract_stems(side_text)
        if not (side_stems & nar_stems):
            missing.append(side_key)
    return missing


def _step_flow_missing_steps(steps: list[dict[str, Any]], narration: Any) -> list[int]:
    """Return 1-based step numbers not referenced in step_flow narration."""
    nar_stems = _extract_stems(str(narration or ""))
    if not nar_stems:
        return [1, 2, 3]

    missing: list[int] = []
    for idx, step in enumerate(steps, start=1):
        if not isinstance(step, dict):
            missing.append(idx)
            continue
        step_text = f"{step.get('title', '')} {step.get('subtext', '')}"
        step_stems = _extract_stems(step_text)
        if not (step_stems & nar_stems):
            missing.append(idx)
    return missing


def _check_text_bounds(
    errors: list[str],
    field_path: str,
    value: Any,
    min_words: int,
    max_words: int,
    max_chars: int,
    hyphen_aware: bool = False,
    spoken: bool = False,
) -> None:
    """Validate non-empty string, word count range, and character limit."""
    if not isinstance(value, str) or not value.strip():
        errors.append(f"{field_path} must be a non-empty string")
        return
    text = value.strip()
    if any(tok in text.lower() for tok in ("[", "]", "comparison heading", "outro heading")):
        errors.append(f"{field_path} contains leaked prompt metadata ('{text}'); rewrite cleanly.")
    if spoken:
        wc = _spoken_word_count(text)
    elif hyphen_aware:
        wc = _split_hyphen_aware_words(text)
    else:
        wc = _word_count(text)
    if len(text) > max_chars:
        errors.append(
            f"{field_path} exceeds {max_chars} chars ({len(text)} chars): '{text}'"
        )
    if wc < min_words or wc > max_words:
        errors.append(
            f"{field_path} must be {min_words}-{max_words} words (got {wc}): '{text}'"
        )


def validate_explainer_json(data: dict[str, Any]) -> list[str]:
    """
    Validate an explainer JSON payload against explainer_schema_v3.json
    and all Track B word/character/icon constraints.

    Returns a list of human-readable error strings (empty list == valid).
    """
    errors: list[str] = []

    if not isinstance(data, dict):
        return ["Root payload must be a JSON object."]

    # 1. Video metadata
    video = data.get("video")
    if not isinstance(video, dict):
        errors.append("Missing 'video' object.")
    else:
        if not isinstance(video.get("title"), str) or not video["title"].strip():
            errors.append("video.title must be a non-empty string.")
        for num_key, expected in (("fps", 30), ("width", 1920), ("height", 1080)):
            if video.get(num_key) != expected:
                errors.append(f"video.{num_key} must equal {expected}.")

    # 2. Style tokens
    style = data.get("style")
    if not isinstance(style, dict):
        errors.append("Missing 'style' object.")
    else:
        for k, expected in STYLE_CLEAN_LIGHT.items():
            if style.get(k) != expected:
                errors.append(f"style.{k} must equal '{expected}'.")

    # 3. Scenes
    scenes = data.get("scenes")
    if not isinstance(scenes, list) or len(scenes) != 4:
        errors.append("scenes must be a list of exactly 4 scenes.")
        return errors

    duration_sum = 0
    for idx, (scene, spec) in enumerate(zip(scenes, SCENE_SPECS)):
        prefix = f"scenes[{idx}] ({spec['type']})"
        if not isinstance(scene, dict):
            errors.append(f"{prefix} must be an object.")
            continue

        if scene.get("id") != spec["id"]:
            errors.append(f"{prefix}.id must be {spec['id']}.")
        if scene.get("type") != spec["type"]:
            errors.append(f"{prefix}.type must be '{spec['type']}'.")
        if scene.get("durationInSeconds") != spec["durationInSeconds"]:
            errors.append(
                f"{prefix}.durationInSeconds must be {spec['durationInSeconds']}."
            )
        else:
            duration_sum += scene["durationInSeconds"]

        stype = spec["type"]
        if stype == "hero_hook":
            _check_text_bounds(errors, f"{prefix}.badge", scene.get("badge"), 2, 3, 20)
            _check_text_bounds(errors, f"{prefix}.headline", scene.get("headline"), 3, 6, 40)
            _check_text_bounds(errors, f"{prefix}.tagline", scene.get("tagline"), 4, 8, 55)
            if scene.get("icon") not in ALLOWED_ICONS_SET:
                errors.append(f"{prefix}.icon '{scene.get('icon')}' is not in ALLOWED_ICONS.")
            _check_text_bounds(errors, f"{prefix}.narration", scene.get("narration"), 15, 25, 300, spoken=True)
            if _has_dangling_fragment(scene.get("narration", "")):
                errors.append(f"{prefix}.narration contains a dangling incomplete sentence; write 2 complete sentences.")

        elif stype == "split_compare":
            _check_text_bounds(errors, f"{prefix}.headline", scene.get("headline"), 3, 6, 42)
            for side_key in ("left", "right"):
                side = scene.get(side_key)
                if not isinstance(side, dict):
                    errors.append(f"{prefix}.{side_key} must be an object.")
                    continue
                _check_text_bounds(errors, f"{prefix}.{side_key}.label", side.get("label"), 2, 3, 22)
                _check_text_bounds(errors, f"{prefix}.{side_key}.stat", side.get("stat"), 2, 4, 22)
                _check_text_bounds(errors, f"{prefix}.{side_key}.subtext", side.get("subtext"), 4, 7, 45)
                lbl_s = str(side.get("label") or "").strip().lower()
                stat_s = str(side.get("stat") or "").strip().lower()
                sub_s = str(side.get("subtext") or "").strip().lower()
                if lbl_s and stat_s and lbl_s == stat_s:
                    errors.append(f"{prefix}.{side_key}.stat duplicates {side_key}.label ('{side.get('stat')}'); put the option name in label and metric/rule in stat.")
                if lbl_s and sub_s and lbl_s == sub_s:
                    errors.append(f"{prefix}.{side_key}.subtext duplicates {side_key}.label ('{side.get('subtext')}'); explain the rule in 5-6 words.")
                if side.get("icon") not in ALLOWED_ICONS_SET:
                    errors.append(f"{prefix}.{side_key}.icon '{side.get('icon')}' is not in ALLOWED_ICONS.")
                if str(side.get("accent", "")).upper() not in ALLOWED_ACCENTS_SET:
                    errors.append(f"{prefix}.{side_key}.accent '{side.get('accent')}' is not an allowed hex color.")
            left = scene.get("left")
            right = scene.get("right")
            if isinstance(left, dict) and isinstance(right, dict):
                for cmp_field in ("label", "stat", "subtext"):
                    lv = str(left.get(cmp_field) or "").strip().lower()
                    rv = str(right.get(cmp_field) or "").strip().lower()
                    if lv and rv and lv == rv:
                        errors.append(
                            f"{prefix}.right.{cmp_field} duplicates left.{cmp_field} ('{right.get(cmp_field)}'); make left and right distinct."
                        )
            _check_text_bounds(errors, f"{prefix}.narration", scene.get("narration"), 25, 40, 450, spoken=True)
            if _has_repetitive_sentences(scene.get("narration", "")):
                errors.append(f"{prefix}.narration contains repetitive sentences; rewrite 2 distinct sentences.")
            if _has_dangling_fragment(scene.get("narration", "")):
                errors.append(f"{prefix}.narration contains a dangling incomplete sentence; write 2 complete sentences.")
            if isinstance(left, dict) and isinstance(right, dict):
                missing_sides = _split_compare_missing_sides(left, right, scene.get("narration", ""))
                if missing_sides:
                    errors.append(
                        f"{prefix}.narration must cover BOTH left and right cards (missing: {', '.join(missing_sides)})."
                    )

        elif stype == "step_flow":
            _check_text_bounds(errors, f"{prefix}.headline", scene.get("headline"), 3, 6, 42)
            steps = scene.get("steps")
            if not isinstance(steps, list) or len(steps) != 3:
                errors.append(f"{prefix}.steps must contain exactly 3 items.")
            else:
                seen_titles: set[str] = set()
                for s_idx, step in enumerate(steps):
                    sp = f"{prefix}.steps[{s_idx}]"
                    if not isinstance(step, dict):
                        errors.append(f"{sp} must be an object.")
                        continue
                    if step.get("step") != s_idx + 1:
                        errors.append(f"{sp}.step must be {s_idx + 1}.")
                    _check_text_bounds(errors, f"{sp}.title", step.get("title"), 2, 3, 20, hyphen_aware=True)
                    if _is_generic_step_title(step.get("title")):
                        errors.append(f"{sp}.title cannot be generic '{step.get('title')}'; use a descriptive 2-3 word action title.")
                    norm_title = str(step.get("title") or "").strip().lower()
                    if norm_title and norm_title in seen_titles:
                        errors.append(f"{sp}.title duplicates an earlier step title.")
                    seen_titles.add(norm_title)
                    _check_text_bounds(errors, f"{sp}.subtext", step.get("subtext"), 3, 5, 32)
                    if _is_step_title_subtext_duplicate(step.get("title"), step.get("subtext")):
                        errors.append(
                            f"{sp}.subtext duplicates {sp}.title ('{step.get('subtext')}'); provide a distinct supporting detail."
                        )
                    if step.get("icon") not in ALLOWED_ICONS_SET:
                        errors.append(f"{sp}.icon '{step.get('icon')}' is not in ALLOWED_ICONS.")
            _check_text_bounds(errors, f"{prefix}.narration", scene.get("narration"), 25, 40, 450, spoken=True)
            if _has_repetitive_sentences(scene.get("narration", "")):
                errors.append(f"{prefix}.narration contains repetitive sentences; rewrite 2 distinct sentences.")
            if _has_dangling_fragment(scene.get("narration", "")):
                errors.append(f"{prefix}.narration contains a dangling incomplete sentence; write 2 complete sentences.")
            if isinstance(steps, list) and len(steps) == 3:
                missing_steps = _step_flow_missing_steps(steps, scene.get("narration", ""))
                if missing_steps:
                    errors.append(
                        f"{prefix}.narration is not aligned with all 3 steps on screen (skipped step(s): {missing_steps}); cover Steps 1, 2, and 3 in order."
                    )

        elif stype == "checklist_outro":
            _check_text_bounds(errors, f"{prefix}.headline", scene.get("headline"), 3, 6, 42)
            items = scene.get("items")
            if not isinstance(items, list) or len(items) != 3:
                errors.append(f"{prefix}.items must contain exactly 3 strings.")
            else:
                for i_idx, item in enumerate(items):
                    _check_text_bounds(errors, f"{prefix}.items[{i_idx}]", item, 5, 9, 55)
                    if _is_dangling_checklist_item(item):
                        errors.append(f"{prefix}.items[{i_idx}] is a dangling fragment ('{item}'); write a complete actionable rule.")
                if len({str(it).strip().lower() for it in items}) < len(items):
                    errors.append(f"{prefix}.items[1] duplicates another checklist item; write 3 distinct rules.")
            _check_text_bounds(errors, f"{prefix}.cta_text", scene.get("cta_text"), 4, 8, 48)
            if scene.get("icon") not in ALLOWED_ICONS_SET:
                errors.append(f"{prefix}.icon '{scene.get('icon')}' is not in ALLOWED_ICONS.")
            _check_text_bounds(errors, f"{prefix}.narration", scene.get("narration"), 25, 35, 420, spoken=True)
            if _has_repetitive_sentences(scene.get("narration", "")):
                errors.append(f"{prefix}.narration contains repetitive sentences; rewrite 2 distinct sentences.")
            if _has_dangling_fragment(scene.get("narration", "")):
                errors.append(f"{prefix}.narration contains a dangling incomplete sentence; write 2 complete sentences.")

    if isinstance(video, dict) and video.get("duration") != duration_sum:
        errors.append(
            f"video.duration ({video.get('duration')}) must equal sum of scene durations ({duration_sum})."
        )

    return errors


# ---------------------------------------------------------------------------
# Ollama Call & JSON Extraction
# ---------------------------------------------------------------------------

def extract_json(raw_text: str) -> dict[str, Any]:
    """Parse JSON from raw LLM output, stripping markdown fences if present."""
    try:
        return json.loads(raw_text)
    except json.JSONDecodeError:
        pass

    fenced = re.search(r"```(?:json)?\s*\n?(.*?)```", raw_text, re.DOTALL)
    if fenced:
        try:
            return json.loads(fenced.group(1).strip())
        except json.JSONDecodeError:
            pass

    brace_match = re.search(r"\{.*\}", raw_text, re.DOTALL)
    if brace_match:
        try:
            return json.loads(brace_match.group(0))
        except json.JSONDecodeError:
            pass

    raise ValueError(f"Could not extract valid JSON from LLM response:\n{raw_text[:400]}")


def call_ollama_json(
    prompt: str,
    model: str = MODEL_NAME,
    url: str = OLLAMA_URL,
    temperature: float = 0.1,
) -> str:
    """Call local Ollama /api/generate with JSON output mode enabled."""
    payload: dict[str, Any] = {
        "model": model,
        "prompt": prompt,
        "format": "json",
        "stream": False,
        "options": {
            "temperature": temperature,
            "num_predict": 1100,
        },
    }
    if "gemma4" in model.lower():
        payload["think"] = False
    try:
        response = requests.post(url, json=payload, timeout=180)
    except requests.ConnectionError as exc:
        raise ConnectionError(
            f"Could not connect to Ollama at {url}. Ensure Ollama is running ('ollama serve')."
        ) from exc
    except requests.Timeout as exc:
        raise RuntimeError("Ollama request timed out after 180 seconds.") from exc

    if response.status_code != 200:
        raise RuntimeError(f"Ollama API returned status {response.status_code}: {response.text[:300]}")

    return response.json().get("response", "")


# ---------------------------------------------------------------------------
# End-to-End Orchestrator
# ---------------------------------------------------------------------------

def generate_explainer_json(
    raw_email_text: str,
    llm_fn: Callable[[str], str] | None = None,
    max_repair_attempts: int = 5,
    model: str = MODEL_NAME,
) -> dict[str, Any]:
    """
    Convert raw HR policy email text into a validated 4-scene explainer JSON.

    Parameters
    ----------
    raw_email_text : str
        Raw HR email or policy announcement text.
    llm_fn : callable, optional
        Custom prompt -> raw JSON string callable (defaults to Ollama).
    max_repair_attempts : int
        Number of targeted LLM repair rounds if word/char validation fails.
    model : str
        Ollama model tag to use when llm_fn is not provided.
    """
    if not raw_email_text or not raw_email_text.strip():
        raise ValueError("Input HR email text cannot be empty.")

    caller = llm_fn or (lambda p: call_ollama_json(p, model=model))
    prompt = build_explainer_prompt(raw_email_text)
    raw_resp = caller(prompt)
    parsed = extract_json(raw_resp)
    normalized = normalize_explainer_payload(parsed)
    errors = validate_explainer_json(normalized)

    attempts = 0
    while errors and attempts < max_repair_attempts:
        attempts += 1
        repair_prompt = build_repair_prompt(raw_email_text, normalized, errors)
        if llm_fn is None:
            repair_raw = call_ollama_json(repair_prompt, model=model, temperature=0.3)
        else:
            repair_raw = caller(repair_prompt)
        repaired_parsed = extract_json(repair_raw)

        # Support both compact flat patch dicts and full-document JSON replies
        if isinstance(repaired_parsed, dict) and "scenes" not in repaired_parsed:
            patched = copy.deepcopy(normalized)
            for k, v in repaired_parsed.items():
                if isinstance(k, str) and k.startswith("scenes[") and isinstance(v, str):
                    try:
                        _set_nested(patched, k, v.strip())
                    except (KeyError, IndexError, TypeError):
                        pass
            normalized = normalize_explainer_payload(patched)
        else:
            normalized = normalize_explainer_payload(repaired_parsed)

        errors = validate_explainer_json(normalized)

        # Apply safe filler compaction inside the loop so 1-2 word overruns
        # settle immediately instead of oscillating across LLM retries.
        if errors:
            spec_map = _get_field_spec_map()
            for err_key in _extract_error_keys(errors):
                if err_key.endswith(".narration"):
                    continue
                spec = spec_map.get(err_key)
                val = _get_nested(normalized, err_key)
                if spec and isinstance(val, str):
                    compacted = _compact_ui_phrase(
                        val, spec["min_w"], spec["max_w"], spec["max_c"]
                    )
                    _set_nested(normalized, err_key, compacted)
            errors = validate_explainer_json(normalized)

    if errors:
        raise ValueError(
            "Explainer JSON failed schema/constraint validation after repair:\n"
            + "\n".join(f"  - {e}" for e in errors)
        )

    return normalized


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Convert raw HR policy email to 4-scene explainer JSON.")
    parser.add_argument("email_file", help="Path to raw HR email text file.")
    parser.add_argument("output_file", nargs="?", help="Optional output JSON path.")
    parser.add_argument("--model", default=MODEL_NAME, help=f"Ollama model name (default: {MODEL_NAME})")
    args = parser.parse_args()

    email_text = Path(args.email_file).read_text(encoding="utf-8")
    result = generate_explainer_json(email_text, model=args.model)

    if args.output_file:
        out_path = Path(args.output_file)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(result, indent=2), encoding="utf-8")
        print(f"Saved validated explainer JSON to {out_path}")
    else:
        print(json.dumps(result, indent=2))
