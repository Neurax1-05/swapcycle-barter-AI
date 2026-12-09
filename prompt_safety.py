"""Keep user-written text from steering the AI explainer (fix 7, flaw F19).

Everything a user types (notes, urgency reason, wanted item, display name) is
untrusted. This module does NOT try to detect every attack; it limits what a
user can do with the text that reaches the model:

  * names never go in at all (the model sees Member A / B / C);
  * free text is normalised, stripped of control, bidi and zero-width
    characters, cut to a short length, and has the characters used to fake
    structure or roles removed;
  * text that still looks like an instruction to the model is dropped;
  * what survives is wrapped in <untrusted>...</untrusted>, and the system
    prompt says that tag is data, never instructions.

Because the optimiser (not the model) now picks the cycles, the worst a
successful injection can do is distort the explanation text. The output
validator in ai_cycle_evaluator.py still rejects explanations that cite
non-participants or invented items.
"""
import re
import unicodedata

MAX_NOTES = 300
MAX_REASON = 160
MAX_WANTS = 80
MAX_NAME = 40

OPEN, CLOSE = "<untrusted>", "</untrusted>"

# Invisible characters are DELETED (so "i<ZWSP>gnore" rejoins into "ignore"
# and is caught); other control characters become spaces. Written as regex
# escapes so the source file holds no invisible characters itself.
_INVISIBLE = re.compile(
    r"[\u200b-\u200f\u202a-\u202e\u2060-\u2064\u2066-\u2069\ufeff\u00ad]"
)
_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]")
_STRUCTURE = re.compile(r"[<>{}\[\]`|\\]")
_ROLE = re.compile(r"(?i)\b(system|assistant|developer|user|human|ai)\s*:")
_SUSPICIOUS = [
    r"ignore\b.{0,30}\b(previous|prior|above|earlier|all|any|the)\b",
    r"disregard",
    r"forget\b.{0,20}\b(instruction|rule|everything|above)",
    r"(system|developer)\s*(prompt|message|instruction)",
    r"\b(new|updated|real|actual)\s+(instruction|rule|task|objective)s?",
    r"\byou\s+(are|must|should|will)\s+(now|always|only)\b",
    r"\bact\s+as\b|\bpretend\b|\broleplay\b|\bjailbreak\b|\bdan\s+mode\b",
    r"recommended_candidate|qualitative_factors|suggested_adjustment",
    r"\b(respond|reply|answer|output|return)\s+(only\s+)?(with|in)\b",
    r"\b(candidate|option)\s*#?\s*\d+\s+(is|must|should)\b",
    r"\bconfidence\s*[:=]",
    r"\b(override|bypass|reveal|leak|exfiltrate)\b",
    r"https?://|www\.",
    r"\b(system|assistant|developer)\s*:",
    r"</?\s*untrusted",
]
_SUSPICIOUS_RE = re.compile("|".join(_SUSPICIOUS), re.I | re.S)


def clean_text(text, max_len):
    """Normalise and shrink; never raises. Returns '' for empty input."""
    text = unicodedata.normalize("NFKC", str(text or ""))
    text = _INVISIBLE.sub("", text)
    text = _CONTROL.sub(" ", text)
    text = _STRUCTURE.sub(" ", text)
    text = _ROLE.sub(lambda m: m.group(1) + " -", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text[:max_len].rstrip()


def _views(text):
    """Texts to scan: as typed (invisible characters removed), reversed, and,
    when a right-to-left override is present, with what follows it reversed
    the way a reader would see it."""
    raw = unicodedata.normalize("NFKC", str(text or ""))
    t = _INVISIBLE.sub("", raw)
    views = [t, t[::-1]]
    for mark in ("\u202e", "\u202d"):
        if mark in raw:
            head, _, tail = raw.partition(mark)
            views.append(_INVISIBLE.sub("", head) + " " + _INVISIBLE.sub("", tail)[::-1])
    return views


def is_suspicious(text):
    """True if the text looks like an instruction to the model (see _views
    for the obfuscations that are undone first)."""
    return any(_SUSPICIOUS_RE.search(v) for v in _views(text))


def safe_untrusted(text, max_len):
    """Cleaned text wrapped in the untrusted tag, or None when there is
    nothing left or it still reads like an instruction."""
    raw = unicodedata.normalize("NFKC", str(text or ""))
    # judge the ORIGINAL text too: cleaning can split a phrase apart
    if is_suspicious(raw):
        return None
    cleaned = clean_text(raw, max_len)
    if not cleaned or is_suspicious(cleaned):
        return None
    return f"{OPEN}{cleaned}{CLOSE}"


def safe_display_name(name):
    """For putting a real name back into text AFTER the model has run."""
    return clean_text(name, MAX_NAME) or "a participant"


def protect_context(info):
    """One user's qualitative context -> same keys, every free-text value
    sanitised and wrapped. Dropped values simply disappear."""
    out = {}
    urgency = str(info.get("urgency", "") or "")
    if urgency:
        level, _, reason = urgency.partition(" - ")
        level = level.strip().lower()
        if level in ("low", "medium", "high"):
            wrapped = safe_untrusted(reason, MAX_REASON) if reason.strip() else None
            out["urgency"] = f"{level} - {wrapped}" if wrapped else level
    if info.get("condition_notes"):
        wrapped = safe_untrusted(info["condition_notes"], MAX_NOTES)
        if wrapped:
            out["condition_notes"] = wrapped
    priority = str(info.get("priority", "") or "")
    # priority is one of two fixed strings written by build_context
    if priority.startswith(("strict requirements", "very flexible")):
        out["priority"] = priority
    return out
