"""Background jobs in plain words: how one is doing, its result as a card, and what he says about a job afterwards
("how is the job going?", "what did you find?", "also check X", "stop the job"). No model is asked for any of it.

A result was written by a model that has read web pages and mail, so it is only ever text: read_card() takes it apart
into an answer, details and sources, and a source is a link only when its address is an ordinary public http(s) one.
"""
from __future__ import annotations

import ipaddress
import re
import time
from collections import deque
from urllib.parse import urlsplit

from jarvis import jobs, textnorm
from jarvis.core import hub

ANSWER, DETAILS, SOURCES = 900, 6000, 12          # the most of each that is kept
RECENT = 24 * 3600                                # "what did you find?" is about a job of the last day

# ---------------------------------------------------------------- the result card
_URL = re.compile(r"https?://[^\s<>\"'`|\\]+", re.I)
_MD_LINK = re.compile(r"\[([^\]\n]{1,200})\]\(\s*([^)\s]+)\s*\)")
_SOURCES = re.compile(r"^\W*(?:sources?|references|links)\b\W*(.*)$", re.I)
_ITEM = re.compile(r"- |\d{1,2}[.)] ")             # a line of a list
_TITLE_ONLY = re.compile(r"^(?:final |short )?(?:answer|report|result|summary|details|findings)\b\s*:?\s*", re.I)


def safe_url(url: str) -> str:
    """The address when it may become a link, else "". Only http and https, to a named public host, with no user name in
    front of it (a bank's name before an "@" goes to whatever stands after it) and nothing hidden inside."""
    url = str(url).strip()
    if not url or len(url) > 800 or re.search(r"[\s\x00-\x20\x7f\"'<>`\\]", url) or jobs.one_line(url, 900) != url:
        return ""
    try:
        parts = urlsplit(url)
        host, _ = (parts.hostname or "").rstrip("."), parts.port
    except ValueError:
        return ""
    if parts.scheme.lower() not in ("http", "https") or "@" in parts.netloc or "." not in host \
            or host.endswith((".local", ".localhost", ".internal", ".lan")):
        return ""
    try:
        if not ipaddress.ip_address(host).is_global:
            return ""
    except ValueError:
        if re.fullmatch(r"[\d.]+|0x[\da-f.x]+", host):      # 127.1, 0x7f.1: other ways to write this Mac's own address
            return ""
    return url


def host_of(url: str) -> str:
    """The site a link really goes to, as shown next to its title. Look-alike letters show as what they are (xn--...)."""
    host = urlsplit(url).hostname or ""
    try:
        host = host.encode("idna").decode()
    except UnicodeError:
        host = ascii(host)[1:-1]
    return host.removeprefix("www.")


def _trim_url(url: str) -> str:
    url = url.rstrip(".,;:!?*_]}")
    while url.endswith(")") and url.count(")") > url.count("("):
        url = url[:-1].rstrip(".,;:!?*_]}")
    return url


def _plain(line: str) -> str:
    """One line of the report without the marks a model puts in: headings, bold, code, table bars."""
    if re.fullmatch(r"\s*\|?[\s:|-]*-{2,}[\s:|-]*", line):
        return ""                                       # the ruler under a table's head, or a dividing line
    line = re.sub(r"^\s*#{1,6}\s*", "", line)
    line = re.sub(r"\*\*|__|`", "", line)
    line = re.sub(r"^\s*[*•‣–-]\s+", "- ", line)
    if line.strip().startswith("|"):
        line = "- " + ", ".join(c.strip() for c in line.strip().strip("|").split("|") if c.strip())
    return jobs.one_line(line, 1500)


def _source(line: str, found: list) -> None:
    m = _URL.search(line)
    url = safe_url(_trim_url(m.group())) if m else ""
    line = re.sub(r"^\s*(?:[-*•] +|\[?\d{1,2}[.)\]] +)+", "", line)
    title = jobs.one_line((line.replace(_trim_url(m.group()), " ") if m else line).strip(" -*•:;,()[]<>|\t" if m else " -*•\t"), 120)
    if url and any(s["url"] == url for s in found) or not (url or title):
        return
    if url and _URL.search(title):
        title = ""                                      # a title that is an address could name another site
    found.append({"title": title or host_of(url), "url": url, "host": host_of(url) if url else ""})


def read_card(text: str, partial: bool = False) -> dict:
    """A report as {"answer", "details", "sources", "partial"}: the first paragraph is the answer."""
    text = str(text or "").replace("\r\n", "\n").replace("\r", "\n")
    linked: list = []

    def md(m):
        if re.match(r"https?://", m.group(2), re.I):
            linked.append(f"{m.group(1)} {m.group(2)}")
        return m.group(1)
    lines, sources, body, in_sources = text.split("\n"), [], [], False
    for raw in lines:
        head = _SOURCES.match(re.sub(r"[*_#`]", "", raw)) if len(raw) < 60 or _URL.search(raw) else None
        if head and (not head.group(1).strip() or _URL.search(raw) or ":" in raw[:14]):
            in_sources = True
            if head.group(1).strip():
                _source(_MD_LINK.sub(r"\1 \2", raw[raw.find(":") + 1:] if ":" in raw[:14] else raw), sources)
            continue
        if in_sources and raw.strip() and (_URL.search(raw) or _ITEM.match(_plain(raw))):
            _source(_MD_LINK.sub(r"\1 \2", raw), sources)
            continue
        if not in_sources or raw.strip():
            body.append(_plain(_MD_LINK.sub(md, raw)))
    for x in linked:
        _source(x, sources)
    if not any(s["url"] for s in sources):              # no list of its own: the addresses named in the text
        for u in _URL.findall("\n".join(body)):
            _source(u, sources)
    while body and not body[0]:
        body.pop(0)
    if body:
        body[0] = _TITLE_ONLY.sub("", body[0]) if ":" in body[0][:16] or len(body[0].split()) < 3 else body[0]
        if not body[0]:
            body.pop(0)
            while body and not body[0]:
                body.pop(0)
    n = 0
    while n < len(body) and body[n] and not (n and _ITEM.match(body[n])):
        n += 1
    answer, rest = " ".join(body[:n]).removeprefix("- "), "\n".join(body[n:]).strip()
    if len(answer) > 420:                               # one long paragraph: its first sentences are the answer
        cut = next((m.end() for m in re.finditer(r"[.!?।](?=\s+[^\s\d])", answer) if m.end() >= 160), 0)
        if cut:
            answer, rest = answer[:cut], (answer[cut:].strip() + "\n\n" + rest).strip()
    rest = re.sub(r"\n{3,}", "\n\n", re.sub(r"^details:?\s*\n", "", rest, flags=re.I))
    if len(rest) > DETAILS:
        rest = rest[:DETAILS].rsplit("\n", 1)[0] + "\n(The rest was too long to keep.)"
    return {"answer": jobs.one_line(answer, ANSWER), "details": rest, "sources": sources[:SOURCES], "partial": partial}


def card_of(job: dict) -> dict | None:
    """The job's result. A job saved by an older version has its report only in its log."""
    card = job.get("card")
    if isinstance(card, dict) and isinstance(card.get("answer"), str):
        # the addresses are checked again here: the file is not trusted more than the report was
        src = [s for s in card.get("sources") or [] if isinstance(s, dict)]
        return {"answer": card["answer"], "details": str(card.get("details") or ""), "partial": bool(card.get("partial")),
                "sources": [{"title": str(s.get("title") or ""), "url": u, "host": host_of(u) if u else ""}
                            for s in src for u in [safe_url(s.get("url") or "")]]}
    for x in reversed(job.get("log") or []):
        for mark, partial in (("Report: ", False), ("Report so far: ", True)):
            if str(x.get("text", "")).startswith(mark) and len(x["text"]) > len(mark):
                return read_card(x["text"][len(mark):], partial)
    return None


def card_text(job: dict) -> str:
    """The result as plain text, to copy or to keep: honest about a job that did not finish."""
    card, out = card_of(job) or {}, [job["goal"]]
    if job.get("status") != jobs.DONE:
        out += [outcome(job), *(f"Done: {s['text']}" if s["state"] == "done" else f"Not done: {s['text']}"
                                for s in jobs.plan_of(job))]
        if card:
            out += ["", "What it had written so far:"]
    out += ["", card.get("answer", ""), "", card.get("details", "")]
    if card.get("sources"):
        out += ["", "Sources:", *(f"- {s['title']}{': ' + s['url'] if s['url'] else ''}" for s in card["sources"])]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(out)).strip()


# ---------------------------------------------------------------- how it is doing
def ago(seconds: float) -> str:
    m = int(max(0, seconds) // 60)
    if m < 1:
        return "less than a minute"
    if m < 60:
        return f"{m} minute{'s' if m != 1 else ''}"
    h = m // 60
    return f"{h} hour{'s' if h != 1 else ''}" + (f" and {m % 60} minutes" if m % 60 > 1 else "")


def last_action(job: dict) -> str:
    """What it is doing or did last, in the words of the activity feed ("Looked up laptop prices")."""
    for x in reversed(job.get("log") or []):
        if str(x.get("text", "")).startswith("Doing: "):
            return x["text"][len("Doing: "):]
    return ""


def waits_for(job: dict) -> str:
    asks = [a for a in job.get("approvals") or [] if a.get("state") == "pending"]
    return (asks[0].get("reason") or str(asks[0].get("tool", "")).replace("_", " ")) if asks else ""


def outcome(job: dict) -> str:
    """For a job that ended early: why, and how far it got. "" for one that is running or finished."""
    st, plan = job.get("status"), jobs.plan_of(job)
    if st not in (jobs.FAILED, jobs.STOPPED, jobs.INTERRUPTED):
        return ""
    why = {jobs.STOPPED: "You stopped it.", jobs.INTERRUPTED: "Jarvis restarted while it was working."}.get(st, "")
    if not why:
        last = next((str(x["text"]) for x in reversed(job.get("log") or [])
                     if str(x.get("text", "")).startswith(("Stopped: ", "Failed: "))), "")
        last = re.sub(r"^(?:Stopped|Failed): (?:\w+(?:Error|Exception): )?", "", last).strip()
        why = last[:1].upper() + last[1:] if last else "It could not finish."
        why = why if why.endswith((".", "!", "?")) else why + "."
    done = sum(s["state"] == "done" for s in plan)
    if plan:
        far = "All of its steps were done, but not the report." if done == len(plan) else \
            f"{done or 'None'} of its {len(plan)} steps {'was' if done == 1 else 'were'} done."
    else:
        n = job.get("steps") or 0
        far = f"It had taken {n} action{'s' if n != 1 else ''}." if n else "It had not done anything yet."
    return f"{why} {far}"


def progress(job: dict) -> str:
    """One plain sentence for the ear, without the goal."""
    if job.get("status") not in (jobs.RUNNING, jobs.WAITING):
        return "It is finished." if job.get("status") == jobs.DONE else outcome(job)
    ran = ago(time.time() - job.get("started_at", time.time()))
    if job["status"] == jobs.WAITING:
        return f"It is waiting for your yes: {_short(waits_for(job), 120)}."
    now = next(((n, s) for n, s in enumerate(jobs.plan_of(job), 1) if s["state"] == "now"), None)
    if now:
        return f"It is on step {now[0]} of {len(job['plan'])}: {_short(now[1]['text'], 100)}. It has been running for {ran}."
    if jobs.plan_of(job):
        return f"Its steps are done and it is writing the report. It has been running for {ran}."
    last = last_action(job)
    return f"It has been running for {ran}" + (f". The last thing it did: {_short(last, 100)}." if last else ".")


def _short(text: str, limit: int) -> str:
    return jobs.one_line(text, limit).rstrip(".")


# ---------------------------------------------------------------- what he says about a job
_lines: deque = deque(maxlen=20)       # what was last said about jobs: "is it done?" right after one is about that job
_which: dict = {}                      # "which job?" was asked: {"line", "act", "arg", "ids"}

_LEAD = r"(?:(?:hey |ok |okay )?jarvis |hey |ok |okay |and |so |please |can you |could you |will you |would you )*"
_TAIL = r"(?: please| now| sir| jarvis| for me| then| yet| so far)*"
_THE = r"(?:(?:the|my|that|your|this) )?"
_IT = {"it", "that", "this", "they", "them"}
# His words must end in it ("the laptop job"): "my job interview" and "my job search" are about his life.
_JOBWORD = re.compile(r"\b(?:background )?(?:jobs?|agents?)$")
_KILL = re.compile(r"(?:stop|halt|kill) all(?: background)?(?: jobs| tasks| agents)?(?: now)?")     # the kill switch (see brain)
_STATUS = [re.compile(_LEAD + p + _TAIL) for p in (
    r"how(?:'s| is| are|s) (?P<w>.+?) (?:going|doing|coming along|coming on|getting on|progressing|looking)(?: along)?",
    r"(?:is|are) (?P<w>.+?) (?:done|finished|ready|complete|still running|still going|running)",
    r"(?:what's|what is|whats|what are) (?P<w>.+?) (?:doing|working on|up to|waiting for)",
    r"(?:what's |what is |whats |give me |tell me )?(?:the )?(?:status|progress) (?:of|on|for|with) (?P<w>.+?)",
    r"(?P<w>(?:the )?(?:background )?jobs?) (?:status|progress)",
    r"how (?:far|far along|long) (?:is|are|has|have) (?P<w>.+?)(?: got| been running| gotten| along)?")]
_FOUND = [re.compile(_LEAD + p + _TAIL) for p in (
    r"what (?:did|have) (?P<w>you|it|they|(?:the|my|that|your) .+?) (?:find|found|found out|find out|come up with|learn)(?: (?:about|on|for) (?P<x>.+?))?",
    r"(?:what's|what is|whats|what was|what were|tell me|read|read me|show me|give me) (?:the |its )?(?:results?|report|findings|outcome)(?: (?:of|from|for|on|about) (?P<w>.+?))?",
    r"(?:what's|what is|whats|what was|tell me|read|read me|show me|give me) (?P<w>(?:the |my |that ).*?\bjob)(?:'s| s)? (?:results?|report|findings)")]
_STOPS = re.compile(_LEAD + r"(?:stop|cancel|end|kill|abort|drop) (?P<w>.+?)" + _TAIL)
_AGAIN = [re.compile(_LEAD + p + _TAIL) for p in (
    r"(?:start|run|try|do) (?P<w>.+?) (?:again|over|once more)", r"(?:restart|resume|redo) (?P<w>.+?)",
    r"(?:start|run|try) again (?P<w>.+?)")]
_SAVE = re.compile(_LEAD + r"(?:save|put|keep) (?:the |that |its |your )?(?P<w>.*?)\b(?:results?|report|findings)(?: (?:of|from) (?P<x>.+?))?"
                           r" (?:as|in|into|to) (?:a |my )?(?:new )?(?P<to>notes?|(?:text )?files?)(?: app)?" + _TAIL)
_VERBS = r"(?:check|look (?:at|into|up|for)|find(?: out)?|compare|include|consider|research|cover)"
_ALSO = [re.compile(p, re.I | re.S) for p in (
    r"^\W*(?:please )?tell (?P<w>(?:the|that|my) (?:.+? )?job)(?: also)? to (?P<t>.+)$",
    r"^\W*(?:please )?add (?:this |that )?to (?P<w>(?:the|that|my) (?:.+? )?job)\s*[:,-]?\s*(?P<t>.+)$",
    r"^\W*(?:for|in|on) (?P<w>(?:the|that|my) (?:.+? )?job)\W+(?:please )?also (?P<t>.+)$",
    r"^\W*(?:(?:and|oh|jarvis|please|can you|could you|while you(?:'re| are) at it),? )*also,? (?:please )?(?P<t>" + _VERBS + r"\b.+)$")]
_FOR_JOB = re.compile(r"\s*,?\s*\b(?:for|in|on|to|with) (?P<w>(?:the|that|my) (?:[\w-]+ ){0,4}?job)\s*(?:too|as well|please)?\W*$", re.I)
# "also check my mail" is said to Jarvis, not to a job that is comparing laptops, unless the job is named.
_HIS_THINGS = (r"(?:e?mails?|inbox|calendar|schedule|messages?|whatsapp|instagram|dms|tasks?|to-?dos?|reminders?|notes?|battery|screen|"
               r"weather|time|date|news|timer|volume|music|phone|wi-?fi|day|week|classes|exams?)")
_HIS = re.compile(r"\bmy (?:\w+ )?" + _HIS_THINGS + r"\b|\b(?:the )?" + _HIS_THINGS + r"(?: (?:today|tomorrow|now|tonight|too|please))*\W*$|"
                  r"\b(?:weather|news)\b", re.I)
_FILLER = set("the a an my that your this these those of for on in to with about and one ones job jobs background agent agents "
              "task other going all both any is it you we".split())
_ORDER = {"first": 0, "1": 0, "one": 0, "second": 1, "2": 1, "two": 1, "third": 2, "3": 2, "three": 2, "fourth": 3,
          "4": 3, "four": 3, "last": -1}


def _tokens(text: str) -> set[str]:
    words = {re.sub(r"'s$", "", w) for w in textnorm.clean(text, "'").split()} - _FILLER
    return {w[:-1] if len(w) > 3 and w.endswith("s") and not w.endswith("ss") else w for w in words if len(w) > 1}


def _last_line() -> str:
    """The last thing Jarvis said before the request in hand."""
    return next((str(e.get("text", "")) for e in reversed(hub.transcript) if e.get("role") == "jarvis"), "")


def said(line: str) -> str:
    """Remember a line about a job as said, so that "it" right after it means that job. Returns the line."""
    _lines.append(line)
    return line


def _about_jobs() -> bool:
    last = _last_line()
    return bool(last) and any(last == x or last == x[:-1] + ", sir." for x in _lines)


def _meant(pool: list[dict]) -> list[dict]:
    """The one job his "it" can only mean: the only one of these that the line he answers named."""
    last = _last_line()
    got = [j for j in pool if _short(j["goal"], 80) in last] if _about_jobs() else []
    return got if len(got) == 1 else []


def _live() -> list[dict]:
    return [j for j in jobs.list_jobs() if j["status"] in (jobs.RUNNING, jobs.WAITING)]


def _choose(pool: list[dict], what: str, whole: bool = False) -> tuple[list[dict], bool]:
    """The jobs his words can mean, and whether they named one ("the laptop job"). whole: every word must be in the goal."""
    want = _tokens(what)
    if not want:
        return pool, False
    scores = [(len(want & _tokens(j["goal"])), j) for j in pool]
    if whole:
        scores = [(s, j) for s, j in scores if s == len(want)]
    best = max((s for s, _ in scores), default=0)
    return [j for s, j in scores if s and s == best], True


def _ask_which(act: str, pool: list[dict], arg: str = "") -> str:
    pool = pool[-4:]
    line = "Which job, sir? " + "; or ".join(f"{n}, {_short(j['goal'], 60)}" for n, j in enumerate(pool, 1)) + "?"
    _which.clear()
    _which.update(line=line, act=act, arg=arg, ids=[j["id"] for j in pool])
    return line


def _which_answer(text: str) -> list[dict] | None:
    """His answer to "Which job?": the jobs it means, or None when he went on to something else."""
    pool = [j for j in (jobs.get_job(i) for i in _which["ids"]) if j]
    words = textnorm.clean(text, "'").split()
    core = [w for w in words if w not in ("the", "one", "job", "number", "please", "sir", "jarvis") or words in ([w], ["number", w])]
    if len(words) <= 4 and core and core[0] in ("both", "all") and _which["act"] == "stop":
        return pool
    if len(core) == 1 and core[0] in _ORDER and (_ORDER[core[0]] < len(pool)):
        return [pool[_ORDER[core[0]]]]
    got, named = _choose(pool, text)
    return got if named and len(got) == 1 and len(words) <= 10 else None


async def _act(act: str, job: dict, arg: str = "") -> str:
    from jarvis import agents
    name = _short(job["goal"], 80)
    if act == "stop":
        if not agents.stop(job["id"]):
            return "That job had already ended, sir."
        plan = jobs.plan_of(jobs.get_job(job["id"]) or {})
        done = sum(s["state"] == "done" for s in plan)
        return f"Stopped, sir: {name}." + (f" {done or 'None'} of its {len(plan)} steps {'was' if done == 1 else 'were'} done." if plan else "")
    if act == "also":
        return jobs.add_note(job["id"], arg) or f"Added to the job, sir: {_short(arg, 100)}. It takes that up at its next step."
    if act == "again":
        try:
            return f"Started again, sir: {_short(agents.restart(job['id'])['goal'], 80)}."
        except RuntimeError as e:
            return str(e)
    if act == "save":
        return (await save(job["id"], arg))[1]
    if act == "found":
        return found(job)
    return f"{name}. {progress(job)}"


def found(job: dict) -> str:
    """The answer aloud; the details and the sources are for the page."""
    card = card_of(job)
    if job["status"] in (jobs.RUNNING, jobs.WAITING):
        return f"It is not finished yet, sir. {progress(job)}"
    jobs.set_fields(job["id"], heard=True, tell="")
    if job["status"] != jobs.DONE:
        return outcome(job) + (f" What it had so far: {_short(card['answer'], 300)}." if card and card["answer"] else "")
    if not card or not card["answer"]:
        return "It finished without a report, sir. What it did is on the Jobs tab."
    late = [n["text"] for n in job.get("notes") or [] if not n.get("given")]
    late_line = f" It ended before it could take up what you added: {_short('; '.join(late), 120)}." if late else ""
    more = late_line + " The details are on the Jobs tab." if card["details"] or card["sources"] else late_line
    end = "" if card["answer"].endswith((".", "!", "?", "।", "…")) else "."
    return re.sub(r"https?://\S+", "a link", card["answer"]) + end + more


async def save(job_id: str, to: str) -> tuple[bool, str]:
    """Keep the result as a note or a text file, through the same tools and gates as when he asks for it in words."""
    from jarvis.tools import registry
    job = jobs.get_job(job_id)
    if not job or not card_of(job):
        return False, "That job has no result to save, sir."
    title, kind = _short(job["goal"], 60), "file" if "file" in to else "note"
    if kind == "note":
        ok, out = await registry.execute("create_note", {"title": title, "body": card_text(job)})
    else:
        name = re.sub(r"[^\w ,-]+", " ", title).strip(" ,-_") or "job"
        path = f"~/Documents/Jarvis/{' '.join(name.split())} {time.strftime('%Y-%m-%d %H.%M.%S')}.txt"
        ok, out = await registry.execute("write_text_file", {"path": path, "content": card_text(job) + "\n"})
    if ok:
        jobs.set_fields(job_id, saved={**(job.get("saved") or {}), kind: time.time()})
        return True, "Saved as a note, sir." if kind == "note" else f"Saved as a file, sir: Documents, Jarvis, {path.rsplit('/', 1)[1]}"
    return False, f"I could not save it: {out}"


async def reply_to(text: str) -> str | None:
    """The answer when he speaks about a background job; None when it is about something else."""
    line = await _reply(text)
    return None if line is None else said(line)


async def _reply(text: str) -> str | None:
    text = text.replace("\u2019", "'")
    if _which:
        asked = dict(_which)
        got = _which_answer(text) if _last_line() == asked["line"] else None
        _which.clear()
        if got:
            return " ".join([await _act(asked["act"], j, asked["arg"]) for j in got])
    n = textnorm.clean(text, "'")
    if not n or len(n) > 400:
        return None
    live = _live()

    def ours(what: str, named: bool) -> bool:
        """Is this about a job at all? It says "job", or names a goal, or is an "it" right after a line about one."""
        return named or bool(_JOBWORD.search(what)) or (set(what.split()) <= _IT and _about_jobs())

    def no_such(what: str) -> str | None:
        """He named a job that does not exist. Only with jobs running, and only for "the ... job", is that worth saying:
        "what is the travel agent doing" is for the model."""
        return "I have no such job running, sir." + _running(live) if live and re.match(r"(?:the|that|your) .*\bjobs?$", what) else None

    if _KILL.fullmatch(n):
        return None                                        # stops all background work, not only the jobs of this moment
    if live and re.fullmatch(_LEAD + r"what (?:are|have) you (?:been )?working on(?: in the background)?" + _TAIL, n):
        n = "how are the jobs going"
    m = _SAVE.fullmatch(n)
    if m:
        pool = [j for j in _ended() if card_of(j)]
        what = f"{m.group('w') or ''} {m.group('x') or ''}".strip()
        got, named = _choose(pool, what)
        if not (_JOBWORD.search(what) or (named and got) or _about_jobs()):
            return None
        return await _one("save", got if named else _newest(pool), m.group("to"), "I have no such report to save, sir.")
    for p in _FOUND:
        m = p.fullmatch(n)
        if m:
            g = m.groupdict()
            what = g.get("x") or g.get("w") or ""
            return await _found(what, live)
    for p in _AGAIN:
        m = p.fullmatch(n)
        if m:
            pool = [j for j in jobs.list_jobs() if jobs.can_restart(j) and time.time() - j.get("ended_ts", 0) < 7 * RECENT]
            got, named = _choose(pool, m.group("w"))
            if not (_JOBWORD.search(m.group("w")) or (set(m.group("w").split()) <= _IT and _about_jobs())):
                return None                                # "restart Safari" is about an app
            cut = [j for j in got if j["status"] == jobs.INTERRUPTED and time.time() - j.get("ended_ts", 0) < RECENT]
            today = [j for j in got if time.time() - j.get("ended_ts", 0) < RECENT]
            return await _one("again", got if named else _meant(got) or cut or today or _newest(got), "",
                              "There is no job to start again, sir.")
    for p in _STATUS:
        m = p.fullmatch(n)
        if m:
            what = m.group("w")
            got, named = _choose(live, what, True)
            # without the word job, only "how is the laptop research going": all his words in the goal, and not "how long is the film"
            if not ours(what, named and bool(got) and p not in (_STATUS[1], _STATUS[5]) and what.startswith(("the ", "that "))):
                continue
            if named and not got:
                return no_such(what)
            if not got:
                last = _newest(_ended())
                return f"No job is running, sir. The last one: {_short(last[0]['goal'], 80)}. {progress(last[0])}" \
                    if last else "No jobs are running, sir."
            got = (_meant(got) if set(what.split()) <= _IT else []) or got
            if len(got) == 1:
                return await _act("status", got[0])
            return f"{len(got)} jobs, sir. " + " ".join([await _act("status", j) for j in got[:4]])
    m = _STOPS.fullmatch(n)
    if m and _JOBWORD.search(m.group("w")) and "suggest" not in n:
        got, named = _choose(live, m.group("w"), True)
        if named and not got:
            return no_such(m.group("w"))
        if re.search(r"\b(?:all|both)\b", m.group("w")) and got and not named:
            return " ".join([await _act("stop", j) for j in got])
        return await _one("stop", got, "", "No job is running, sir.")
    for i, p in enumerate(_ALSO):
        m = p.match(text.strip())
        if not m:
            continue
        g = m.groupdict()
        what, words = g.get("w") or "", (g.get("t") or "").strip()
        tail = _FOR_JOB.search(words)
        if tail and not what:
            what, words = tail.group("w"), words[:tail.start()]
        if not what and (not live or _HIS.search(words) or not _about_jobs()):
            return None                                    # said to Jarvis, not to a job
        got, named = _choose(live, what)
        words = re.sub(r"^also\s+", "", words, flags=re.I).strip(" .,!")
        if named and not got and not live:
            return None                                    # "tell my recruiter's job ...": there is no job to tell
        if re.fullmatch(r"(?:please )?(?:stop|cancel|quit|end|abort)(?: (?:it|now|working|please))*", words, re.I):
            return await _one("stop", got, "", no_such(what) or "No job is running, sir.")
        return await _one("also", got, words, "I have no such job running, sir." + _running(live) if named else "No job is running, sir.")
    return None


def _ended() -> list[dict]:
    """Jobs that ended within the last day."""
    return [j for j in jobs.list_jobs() if j["status"] in jobs.FINISHED and time.time() - j.get("ended_ts", 0) < RECENT]


def _newest(pool: list[dict]) -> list[dict]:
    return [max(pool, key=lambda j: j.get("ended_ts", 0))] if pool else []


def _running(live: list[dict]) -> str:
    return f" Running: {'; '.join(_short(j['goal'], 60) for j in live[:4])}." if live else ""


async def _one(act: str, got: list[dict], arg: str, none: str) -> str:
    if not got:
        return none
    return await _act(act, got[0], arg) if len(got) == 1 else _ask_which(act, got, arg)


async def _found(what: str, live: list[dict]) -> str | None:
    bare = not _tokens(what.replace("you", ""))
    ended = _ended()
    if not bare:                                           # "what did you find about laptops?"
        got, _ = _choose(live + ended, what)
        return await _one("found", got, "", "I have no such job, sir.") if got or _JOBWORD.search(what) else None
    new = [j for j in ended if not j.get("heard") and card_of(j)]
    if new:                                                # finished, and not yet told what it found
        line = await _one("found", new, "", "")
        # he may mean something else Jarvis just looked up: say which job this is about
        return line if len(new) > 1 or _about_jobs() or _JOBWORD.search(what) else f"The job \"{_short(new[0]['goal'], 80)}\": {line}"
    if live:
        return await _act("found", live[0]) if len(live) == 1 else _ask_which("found", live)
    last = _newest([j for j in ended if card_of(j)])
    return await _one("found", last, "", "No job has found anything today, sir.") \
        if _about_jobs() or _JOBWORD.search(what) else None


def overview() -> str:
    """For the background_jobs tool: the jobs of the last day, so the model can answer what the phrases above miss."""
    rows = []
    for j in (_live() + sorted(_ended(), key=lambda j: j.get("ended_ts", 0), reverse=True))[:8]:
        if hub.provider != "local" and j.get("on", "local") == "local":      # (no "on": saved before that was written down)
            rows.append(f"A job from the local model ({j.get('status')}). What it is about stays on this Mac; he can see it on the Jobs tab.")
            continue
        row, card = f"Job: {_short(j['goal'], 200)}\n{progress(j)}", card_of(j)
        if card and card["answer"]:
            row += f"\n{'So far' if card['partial'] else 'Result'}: {card['answer']}\n{card['details'][:800]}"
        rows.append(row)
    return "\n\n".join(rows) or "No background jobs today."
