"""What Jarvis knows about the user, kept as small structured notes on this Mac.

Each note has a kind (who he is, a preference, a person, a place, a routine, a project, other), when
it was learned and last used, and how often it has been used. Notes are not all dumped into every
request: context(query) picks the ones that matter for what he just said (plus the identity basics),
so the prompt stays small as the memory grows.

Storage: memory.json, version 2. The old format (a plain list of sentences) is converted on first
read, and the old file is kept beside it as memory.json.v1.bak.
Changes: a new note that says the same thing updates the old one instead of doubling it, and a note
about the same subject ("lives in ...", "is from ...") replaces the old one, keeping the old text in
its history.
"""
from __future__ import annotations

import json
import re
import time
import uuid

from jarvis import config

MAX_NOTES = 200
KEEP_DAYS = 365           # unused notes older than this are let go (pinned ones never)
CONTEXT_LIMIT = 12
KINDS = ("identity", "preference", "person", "place", "routine", "project", "other")
_WORD = re.compile(r"[a-z0-9]+")
_STOP = {"the", "a", "an", "is", "are", "was", "he", "his", "him", "has", "have", "to", "of", "and", "in", "on",
         "for", "with", "that", "this", "it", "be", "at", "by", "or", "as", "from", "wants", "want", "likes", "like"}
# Facts about one thing that can only have one current value: where he lives, where he studies, works.
_SUBJECT = re.compile(r"\b(he )?(lives in|lives at|is from|stays in|based in|studies at|works at|works for)\b", re.I)
_SMALL_TALK = re.compile(r"^(?:you|i) (?:asked|said|told me|greeted|wished)\b", re.I)
_focus = ""               # what he is talking about right now (set by the brain each turn)

# ---------------------------------------------------------------- storage

_ASKING = {"my", "me", "mine", "what", "about", "do", "you", "know", "remember",   # words of the question itself
           "who", "when", "where", "which", "how", "called", "named", "name", "does", "did", "tell"}


# Words that end in s but are not plurals (a plain "-ics" or "-ews" rule would also keep "topics" and "reviews").
_NOT_PLURAL = {"news", "physics", "mathematics", "maths", "economics", "politics", "ethics", "electronics",
               "genetics", "statistics", "athletics", "linguistics", "logistics", "graphics", "mechanics",
               "series", "species", "always", "perhaps", "towards", "lens", "gas"}


def _singular(w: str) -> str:
    if len(w) <= 3 or not w.endswith("s") or w.endswith(("ss", "us", "is")) or w in _NOT_PLURAL:
        return w                                       # "news", "physics", "this", "bus", "analysis"
    if w.endswith("zzes"):
        return w[:-3]                                  # "quizzes"
    if w.endswith(("sses", "xes", "zes", "ches", "shes", "uses")):
        return w[:-2]                                  # "classes", "boxes", "matches", "buses"
    return w[:-1]


def _fold(w: str) -> str:
    if len(w) > 3 and w.endswith("ie"):
        return w[:-2] + "i"
    if len(w) > 3 and w.endswith("y"):
        return w[:-1] + "i"
    return w


def _forms(w: str) -> set[str]:
    """The forms a word is matched by: its stem, and for an "-es" plural also the cut that keeps the "e"
    ("houses": "hous" and "house"; "headaches": "headach" and "headache")."""
    out = {_stem(w)}
    if w.endswith("es") and len(w) > 4 and not w.endswith("zzes"):
        out.add(_fold(w[:-1]))
    return out


def _stem(w: str) -> str:
    """One form for a word and its plural: "exams" and "exam" match, "cities" and "city", "movies" and "movie"
    (a final "y" or "ie" is folded to "i" on both sides). Words that only end in s are left alone."""
    return _fold(_singular(w))


def _tokens(text: str) -> set[str]:
    from jarvis import textnorm
    return {w for w in textnorm.words(text) if w not in _STOP and len(w) > 1}


def _similar(a: str, b: str) -> float:
    ta, tb = _tokens(a), _tokens(b)
    if not ta or not tb:
        return 0.0
    return len(ta & tb) / len(ta | tb)


_HIM = {"he", "i", "user", "sir"}
_ADVERBS = {"the", "now", "currently", "also", "still", "actually", "really", "just", "always", "and", "but"}


def _owner(before: str) -> str:
    """Whom a note is about, from the words before its verb: "" for him, else the words ("his sister")."""
    words = [w for w in re.findall(r"[^\W_]+", before.lower()) if w not in _ADVERBS]
    him = _HIM | set(config.USER_NAME.lower().split())
    if not words or words[-1] in _HIM or all(w in him for w in words):
        return ""                                      # "He lives in", "He now lives in", "Lives in"
    if words[0] in him and re.search(r"(?:,|\band|\bbut)\s*(?:now |currently |also |still )*$", before, re.I):
        return ""                                      # "He studies at a university and lives in"
    return " ".join(words)


def _subject(text: str) -> str:
    """The one-value-only relation this note states and whom it is about ("his sister|lives in"), or "" if it states
    none: a fact about his sister never stands in for one about him."""
    m = _SUBJECT.search(text)
    return f"{_owner(text[:m.start(2)])}|{m.group(2).lower()}" if m else ""


_NEGATION = re.compile(r"\b(?:not|no|never|without|cannot)\b|n['\u2019]t\b", re.I)
_DATE_WORD = re.compile(r"(?:\w*\d\w*|jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sept?(?:ember)?"
                        r"|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?|(?:mon|tues|wednes|thurs|fri|satur|sun)day)")


_NUMBERED = re.compile(r"\b(semester|sem|unit|chapter|year|class|phase|part|lab|assignment|project|paper|module|level)\s+(\d+)", re.I)


def _other_one(old: str, new: str) -> bool:
    """The same kind of fact about another numbered thing: "85 marks in semester 1" is no older version of "85 marks in
    semester 2". Only when both give a further number; "he is in semester 2" does replace "he is in semester 1"."""
    a, b = (dict((k.lower(), n) for k, n in _NUMBERED.findall(t)) for t in (old, new))
    more = all(re.search(r"\d", _NUMBERED.sub("", t)) for t in (old, new))
    return more and any(k in b and b[k] != n for k, n in a.items())


def _corrects(old: str, new: str) -> bool:
    """Nearly the same words, but the new note gives another number or date, or says the opposite: a correction, not
    the same thing said again."""
    if bool(_NEGATION.search(old)) != bool(_NEGATION.search(new)):
        return True
    a, b = (set(re.findall(r"[^\W_]+", t.lower())) for t in (old, new))
    return any(_DATE_WORD.fullmatch(w) for w in b - a)


def _load() -> list[dict]:
    try:
        d = json.loads(config.MEMORY_FILE.read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        return []
    except (ValueError, OSError):                            # damaged or unreadable: kept aside, never overwritten as if empty
        from jarvis import store
        d = store.load_json(config.MEMORY_FILE, dict, "memory")
    if isinstance(d, dict) and isinstance(d.get("notes"), list):
        return [n for n in d["notes"] if isinstance(n, dict) and str(n.get("text", "")).strip()]
    if isinstance(d, list):                                  # version 1: a plain list of sentences
        now = time.time()
        notes = [_note(str(f), now=now) for f in d if str(f).strip()]
        try:
            bak = config.MEMORY_FILE.with_name(config.MEMORY_FILE.name + ".v1.bak")
            if not bak.exists():
                bak.write_text(config.MEMORY_FILE.read_text())
        except OSError:
            pass
        _write(notes)
        return notes
    return []


def _write(notes: list[dict]) -> None:
    if len(notes) > MAX_NOTES:
        # Over the cap: pinned notes always stay; the rest are kept by rank (newest first on ties), in original order.
        pinned = [n for n in notes if n.get("pinned")]
        room = max(0, MAX_NOTES - len(pinned))
        rest = [(i, n) for i, n in enumerate(notes) if not n.get("pinned")]
        top = sorted(rest, key=lambda p: (_rank(p[1]), p[0]), reverse=True)[:room]
        keep = {id(n) for n in pinned} | {id(n) for _, n in top}
        notes = [n for n in notes if id(n) in keep]
    config.save_text(config.MEMORY_FILE, json.dumps({"version": 2, "notes": notes}, indent=1))


def _note(text: str, kind: str = "", now: float | None = None, source: str = "said") -> dict:
    t = now or time.time()
    return {"id": uuid.uuid4().hex[:8], "text": " ".join(text.split()), "kind": kind if kind in KINDS else _guess_kind(text),
            "created": t, "updated": t, "used": 0, "last_used": 0, "source": source, "pinned": False, "history": []}


def _guess_kind(text: str) -> str:
    t = text.lower()
    if re.search(r"\b(name is|is a (university |college )?student|studies|age|years old|born|from|lives)\b", t):
        return "identity"
    if re.search(r"\b(likes|loves|hates|prefers|wants|dislikes|favourite|favorite|enjoys)\b", t):
        return "preference"
    if re.search(r"\b(mom|dad|brother|sister|friend|boss|teacher|manager|wife|husband|cousin)\b", t):
        return "person"
    if re.search(r"\b(every|each|usually|always|routine|daily|weekly|each morning|at night)\b", t):
        return "routine"
    if re.search(r"\b(project|building|working on|startup|channel)\b", t):
        return "project"
    return "other"


# ---------------------------------------------------------------- the public API (same names as before)

def facts() -> list[str]:
    """Every note's text, most important first. Kept for the older callers."""
    return [n["text"] for n in sorted(_load(), key=_rank, reverse=True)]


def add(fact: str, kind: str = "") -> bool:
    """Learn a note. Returns False when it was already known (it refreshes the old one)."""
    fact = " ".join(str(fact).split())
    if not fact or _SMALL_TALK.match(fact):   # "You asked how I am" is not a fact about him
        return False
    notes = _load()
    now = time.time()
    subj = _subject(fact)
    if any(n["text"].lower() == fact.lower() for n in notes):
        same = [n for n in notes if n["text"].lower() == fact.lower()]
    else:
        same = [n for n in notes if _similar(n["text"], fact) >= 0.75
                and not (subj and _subject(n["text"]) and _subject(n["text"]) != subj)    # (his brother is not his sister)
                and not _other_one(n["text"], fact)]
    for n in same:                                           # the same thing said again
        if n["text"].lower() != fact.lower() and _corrects(n["text"], fact):
            if n.get("pinned"):
                continue                                     # a pinned note never goes: the correction is kept beside it
            n.setdefault("history", []).append({"text": n["text"], "until": now})
            n.update(text=fact, updated=now, source="said")
            _write(notes)
            return True
        n["updated"] = now
        _write(notes)
        return False
    if subj:                                                 # the same subject, newer wording: replace
        for n in notes:
            if _subject(n["text"]) == subj and not n.get("pinned"):
                n.setdefault("history", []).append({"text": n["text"], "until": now})
                n.update(text=fact, updated=now, source="said")
                _write(notes)
                return True
    notes.append(_note(fact, kind or _guess_kind(fact), now=now))
    _write(notes)
    return True


def _flat(text) -> str:
    """Lower case with every run of spaces or line breaks as one space, so spacing never decides a match."""
    return " ".join(str(text).lower().split())


_EDGES = " \t\n'\"`.,;:!?()[]{}\u2018\u2019\u201c\u201d"


def _bare(text) -> str:
    """_flat, without quotes or punctuation at the ends: "'he lives in Pune.'" is still the note's words."""
    return _flat(text).strip(_EDGES)


def forget(text: str) -> list[str]:
    """Remove every note that contains this text as whole words (or whose id is this id). Returns what went.
    Text that is only small words ("he", "the") forgets nothing: as a plain substring it matched every note."""
    t = _bare(text)
    notes = _load()
    words = re.compile(r"(?<![a-z0-9])" + re.escape(t) + r"(?![a-z0-9])") if t and _tokens(t) else None
    gone = [n for n in notes if t and (t == n["id"] or (words and words.search(_flat(n["text"]))))]
    if gone:
        _write([n for n in notes if n not in gone])
    return [n["text"] for n in gone]


def pin(text: str) -> bool:
    """Never let this note go and always include it."""
    notes = _load()
    t = _bare(text)
    words = re.compile(r"(?<![a-z0-9])" + re.escape(t) + r"(?![a-z0-9])") if t and _tokens(t) else None
    hit = next((n for n in notes if t and (t == n["id"] or (words and words.search(_flat(n["text"]))))), None)
    if not hit:
        return False
    hit["pinned"] = True
    _write(notes)
    return True


def focus(text: str) -> None:
    """Tell the memory what he is talking about now, so the right notes come up."""
    global _focus
    _focus = str(text or "")


def _rank(n: dict) -> float:
    age_days = max(0.0, (time.time() - n.get("updated", 0)) / 86400)
    recency = 1.0 / (1.0 + age_days / 30)
    return (100 if n.get("pinned") else 0) + (5 if n.get("kind") == "identity" else 0) + 2 * recency + min(n.get("used", 0), 20) * .1


def context(query: str = "", limit: int = CONTEXT_LIMIT, require_match: bool = False) -> list[str]:
    """The notes that matter for this request: pinned and identity basics, then what the words match,
    then the most recently used or updated. Bumps their use counts. require_match: only notes that share a word
    with the query (a lookup must not answer with unrelated notes)."""
    notes = _load()
    q = _tokens(query or _focus)
    if require_match:
        q = {f for w in q - _ASKING for f in _forms(w)}
        # Nothing left but words about him ("what do you know about me"): the question is about him as a whole,
        # so his top notes are the answer (ranked as usual, no word filter).
        require_match = bool(q)
    scored = []
    for n in notes:
        words = {f for w in _tokens(n["text"]) for f in _forms(w)} if require_match else _tokens(n["text"])
        overlap = len(q & words) if q else 0
        if require_match and not overlap:
            continue
        scored.append((_rank(n) + overlap * 8, n))
    scored.sort(key=lambda x: x[0], reverse=True)
    picked = [n for _, n in scored[:limit]]
    now = time.time()
    for n in picked:
        n["used"] = n.get("used", 0) + 1
        n["last_used"] = now
    if picked:
        _write(notes)
    return [n["text"] for n in picked]


def prune() -> int:
    """Let go of notes nobody has needed for a long time. Pinned notes stay. Returns how many went."""
    notes = _load()
    cutoff = time.time() - KEEP_DAYS * 86400
    keep = [n for n in notes if n.get("pinned") or max(n.get("last_used", 0), n.get("updated", 0)) >= cutoff]
    if len(keep) != len(notes):
        _write(keep)
    return len(notes) - len(keep)


def grouped() -> str:
    notes = _load()
    if not notes:
        return "Nothing saved yet."
    lines = []
    for kind in KINDS:
        items = [n["text"] for n in notes if n.get("kind") == kind]
        if items:
            lines.append(f"{kind.capitalize()}:")
            lines += [f"- {t}" for t in items]
    return "\n".join(lines)


# ---------------------------------------------------------------- the memory graph (for the dashboard's Memory tab)

def graph(max_links_per_note: int = 3) -> dict:
    """The notes as a graph: one node per note, one hub per kind (so related notes are never far apart),
    and a link between two notes that share a meaningful word. Nodes carry what the dashboard needs to draw
    them. Read-only: it does not change memory."""
    notes = _load()
    nodes = [{"id": n["id"], "label": n["text"], "kind": n.get("kind", "other"), "pinned": bool(n.get("pinned")),
              "used": int(n.get("used", 0)), "updated": n.get("updated", 0), "kind_node": False} for n in notes]
    links = []
    kinds = sorted({n.get("kind", "other") for n in notes})
    for k in kinds:
        nodes.append({"id": "kind:" + k, "label": k, "kind": k, "pinned": False, "used": 0, "updated": 0,
                      "kind_node": True})
    for n in notes:
        links.append({"source": n["id"], "target": "kind:" + n.get("kind", "other"), "why": "kind"})
    toks = {n["id"]: _tokens(n["text"]) for n in notes}
    for i, a in enumerate(notes):
        scored = []
        for b in notes[i + 1:]:
            shared = toks[a["id"]] & toks[b["id"]]
            if shared:
                scored.append((len(shared), b["id"], sorted(shared)[0]))
        for score, bid, word in sorted(scored, reverse=True)[:max_links_per_note]:
            links.append({"source": a["id"], "target": bid, "why": word})
    return {"nodes": nodes, "links": links, "count": len(notes)}
