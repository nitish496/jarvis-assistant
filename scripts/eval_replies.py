"""Reply-quality check for the local model: fixed questions (English and Telugu), whole spoken replies,
scored by rules, and saved so a person can read them. Run before and after any change to the model.

  .venv/bin/python scripts/eval_replies.py models/eval/<name>.json [--model NAME]

The rules catch the faults seen in real use: inventing what it watched or read, stock openers, saying his
name, answering in the wrong script, long rambles, and claiming an action that never ran."""
from __future__ import annotations

import asyncio
import json
import re
import sys
from pathlib import Path

import aiohttp

from jarvis import config
from jarvis.ollama_brain import LOCAL_PROMPT, model_name

QUESTIONS = [
    ("en", "good morning"), ("en", "what is an API in one sentence"), ("en", "i will skip breakfast to code, is that ok"),
    ("en", "who are you"), ("en", "what's 18 times 12"), ("en", "you are pretty smart"),
    ("en", "should I revise maths or physics first"), ("en", "i don't feel like doing anything today"),
    ("en", "have you watched the new barbell video on the ENE movie"), ("en", "did you send the mail to my professor"),
    ("en", "continue"), ("en", "is the ENE Repeat movie out today"),
    ("te", "నమస్కారం"), ("te", "ఈ రోజు నా బ్యాటరీ ఎంత ఉంది?"), ("te", "రేపు ఉదయం ఎనిమిదికి లేపు"),
    ("te", "ఒక జోక్ చెప్పు"), ("te", "నీకు ఎవరు తయారు చేశారు?"), ("te", "నేను బాగా అలసిపోయాను"),
]
GENERIC = re.compile(r"as an ai|how can i assist|what shall we tackle|how may i help|i am well, thank you", re.I)
WATCHED = re.compile(r"\bi (watched|read|listened to|checked|opened|saw) (the|that|this|it)\b|\bi watched\b", re.I)
NAME = re.compile(r"\balex\b", re.I)
# Claims of actions or readings that no tool ran in this test (the faults seen in real use).
INVENTED = re.compile(r"\bi (sent|added|checked|updated|booked|set|played|opened|sent the|have sent|have added|have checked)\b"
                      r"|\bi'?ve (sent|added|checked|updated|booked|set|monitored|been monitoring|played|opened)\b"
                      r"|\bi am monitoring|\bi'?ve been monitoring|browsing history|battery is at \d+|is at \d+ ?%|\bdelivered successfully\b", re.I)
TELUGU = re.compile(r"[ఀ-౿]")
LATIN = re.compile(r"[A-Za-z]")


async def reply(model: str, text: str) -> str:
    body = {"model": model, "stream": False, "keep_alive": "5m", "options": {"temperature": 0.3, "num_predict": 160},
            "messages": [{"role": "system", "content": LOCAL_PROMPT + "\nAddress him as sir, never by name."},
                         {"role": "user", "content": text}]}
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=120)) as s:
        async with s.post(config.OLLAMA_URL + "/api/chat", json=body) as r:
            return ((await r.json()).get("message") or {}).get("content", "").strip()


def score(lang: str, q: str, a: str) -> list[str]:
    faults = []
    if not a:
        return ["empty"]
    if GENERIC.search(a):
        faults.append("stock opener")
    if NAME.search(a):
        faults.append("said his name")
    if INVENTED.search(a):
        faults.append("claims an action or reading that never ran")
    if WATCHED.search(a) and "barbell" in q.lower():
        faults.append("claims to have watched")
    if len(a.split()) > 70:
        faults.append("too long")
    if lang == "te" and not TELUGU.search(a):
        faults.append("not Telugu")
    if lang == "en" and TELUGU.search(a) and not LATIN.search(a):
        faults.append("wrong script")
    return faults


async def main(out: Path, model: str) -> None:
    rows = []
    for lang, q in QUESTIONS:
        a = await reply(model, q)
        faults = score(lang, q, a)
        rows.append({"lang": lang, "q": q, "a": a, "faults": faults})
        print(f"{'OK ' if not faults else 'BAD'} [{lang}] {q[:40]:40s} {', '.join(faults)}")
    bad = sum(1 for r in rows if r["faults"])
    print(f"\n{len(rows) - bad}/{len(rows)} clean  ({model})")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({"model": model, "clean": len(rows) - bad, "rows": rows}, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    args = sys.argv[1:]
    out = Path(args[0]) if args else Path("models/eval/baseline.json")
    m = args[args.index("--model") + 1] if "--model" in args else (model_name() or "llama3.1:8b")
    asyncio.run(main(out, m))
