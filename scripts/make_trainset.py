"""Turn scripts/train_data.py into training files for the local model.
    PYTHONPATH=. .venv/bin/python scripts/make_trainset.py     -> models/train/{train,valid}.jsonl
Every lesson ends on one reply from Jarvis (a tool call or spoken words); only that reply is
learned, the turns before it are the setting."""
import json, random, re, sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import jarvis.tools  # noqa: F401,E402
from jarvis.ollama_brain import LOCAL_PROMPT, pick_tools  # noqa: E402
from jarvis.tools import registry  # noqa: E402
from train_data import FLOWS, SLOTS, TALK, TOOLS  # noqa: E402

rnd = random.Random(11)
OUT = Path(__file__).parent.parent / "models" / "train"
PARAMS = registry.tool_params()
DAYS = ["Monday 16 November 2026, 08:10", "Tuesday 02 March 2027, 21:45", "Friday 20 November 2026, 13:05",
        "Sunday 15 November 2026, 17:30", "Wednesday 09 December 2026, 10:20", "Saturday 23 January 2027, 23:02",
        "Thursday 04 February 2027, 06:55"]
FACTS = ["", "", "", " What you know about him: He is a university student. His name is Alex.",
         " What you know about him: His exam is on Friday. He prefers dark mode."]


def system() -> str:
    return LOCAL_PROMPT + f"\nIt is {rnd.choice(DAYS)}.{rnd.choice(FACTS)}"


def voice(text: str) -> str:
    """Typed text is lower case; speech-to-text gives capitals and full stops. Teach both."""
    r = rnd.random()
    if r < 0.45:
        return text
    t = text[0].upper() + text[1:]
    if r < 0.8 and t[-1] not in ".?!":
        t += "?" if re.match(r"(?i)(what|who|how|is|are|do|does|can|could|will|any|which|where|why|should)\b", t) else "."
    return ("Jarvis, " + t[0].lower() + t[1:]) if r > 0.93 else t


def tools_for(text: str, need: list[str], bare: bool = False) -> list[dict]:
    if bare:
        return []
    picked = pick_tools(text, PARAMS)
    names = [t["name"] for t in picked]
    for n in need:
        if n not in names:
            picked = picked[:11] + [next(t for t in PARAMS if t["name"] == n)]
            names.append(n)
    rnd.shuffle(picked)
    return [{"type": "function", "function": {"name": t["name"], "description": t.get("description", ""),
                                              "parameters": t["input_schema"]}} for t in picked]


def call(name: str, args: dict) -> dict:
    return {"role": "assistant", "content": "", "tool_calls": [{"type": "function",
                                                                "function": {"name": name, "arguments": args}}]}


def lessons(turns: list[tuple]) -> list[dict]:
    """One conversation -> one lesson per reply Jarvis makes in it."""
    msgs, out, need = [], [], [t[1] for t in turns if t[0] == "call"]
    users = [t[1] for t in turns if t[0] == "u"]
    sysmsg = {"role": "system", "content": system()}
    last_user = ""
    for t in turns:
        if t[0] == "u":
            last_user = t[1]
            msgs.append({"role": "user", "content": voice(t[1])})
            continue
        if t[0] == "res":
            msgs.append({"role": "tool", "content": t[2]})
            continue
        msgs.append(call(t[1], t[2]) if t[0] == "call" else {"role": "assistant", "content": t[1]})
        bare = not need and rnd.random() < 0.3
        out.append({"messages": [sysmsg] + [dict(m) for m in msgs], "tools": tools_for(last_user, need, bare)})
    return out


def fill(obj, slots: dict):
    if isinstance(obj, str):
        m = re.fullmatch(r"\{(\w+)\}", obj)
        return slots[m.group(1)] if m else obj.format(**{k: str(v) for k, v in slots.items()})
    if isinstance(obj, dict):
        return {k: fill(v, slots) for k, v in obj.items()}
    return obj


def main() -> None:
    convs = [[("u", u), ("a", a)] for u, a in TALK] + [list(f) for f in FLOWS] * 2
    for name, asks, args, result, replies in TOOLS:
        assert name in registry.REGISTRY, name
        assert set(args) <= set(registry.REGISTRY[name].input_schema["properties"]), (name, args)
        for ask in asks:
            for _ in range(2):
                slots = {k: rnd.choice(v) for k, v in SLOTS.items()}
                convs.append([("u", fill(ask, slots)), ("call", name, fill(args, slots)),
                              ("res", name, fill(result, slots)), ("a", fill(rnd.choice(replies), slots))])
    for f in FLOWS:
        for t in f:
            if t[0] == "call":
                assert t[1] in registry.REGISTRY and set(t[2]) <= set(registry.REGISTRY[t[1]].input_schema["properties"]), t
    rows = [row for c in convs for row in lessons(c)]
    rnd.shuffle(rows)
    cut = max(40, len(rows) // 25)
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "valid.jsonl").write_text("\n".join(json.dumps(r) for r in rows[:cut]) + "\n")
    (OUT / "train.jsonl").write_text("\n".join(json.dumps(r) for r in rows[cut:]) + "\n")
    asked = {t[1].lower() for c in convs for t in c if t[0] == "u"}
    print(f"{len(convs)} conversations -> {len(rows) - cut} training lessons, {cut} held back for checking")
    (OUT / "asked.json").write_text(json.dumps(sorted(asked)))


main()
