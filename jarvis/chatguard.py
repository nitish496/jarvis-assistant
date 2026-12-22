"""Is this remark just a feeling or a bit of chat? Then Jarvis answers it in his own words and looks nothing up.
Measured: "I have an exam tomorrow and I feel nervous" made him check the calendar, tasks, reminders, mail, WhatsApp and the
weather, one model round after another (8 to 27 s when the model was slow). Deliberately narrow: it needs a feeling or thanks
word, and no question, no request word, no topic that a tool serves."""
from __future__ import annotations

from jarvis import textnorm

FEELING = {
    "nervous", "tired", "bored", "stressed", "anxious", "sad", "happy", "excited", "worried", "scared", "afraid", "lonely",
    "exhausted", "overwhelmed", "feel", "feeling", "feels", "felt", "upset", "angry", "annoyed", "frustrated", "sleepy",
    "proud", "relieved", "nervousness", "panicking", "panic", "depressed", "miserable", "thanks", "thank", "love", "great",
    "awesome", "amazing", "wonderful", "cheers",
    # Telugu and Hindi: nervous, tension, tired, bored, sad, happy, scared, thanks
    "భయంగా", "భయం", "టెన్షన్", "అలసటగా", "అలసట", "బోర్", "బాధగా", "బాధ", "సంతోషంగా", "సంతోషం", "ధన్యవాదాలు", "థాంక్స్",
    "घबराहट", "घबरा", "थका", "थकान", "बोर", "उदास", "खुश", "डर", "धन्यवाद", "शुक्रिया",
}
# anything that asks for something, or names something a tool serves: then the model may use its tools
ASKS = {
    "remind", "reminder", "reminders", "add", "set", "play", "open", "send", "check", "show", "find", "search", "save", "call",
    "message", "text", "email", "mail", "inbox", "schedule", "book", "plan", "tell", "what", "when", "where", "how", "who", "why",
    "which", "can", "could", "would", "will", "please", "need", "want", "music", "song", "songs", "listen", "weather", "news",
    "calendar", "task", "tasks", "timer", "alarm", "note", "notes", "file", "files", "whatsapp", "instagram", "battery", "volume",
    "mute", "lock", "screen", "brightness", "start", "stop", "turn", "switch", "create", "delete", "remove", "cancel", "make",
    "give", "help", "close", "quit", "exit", "dim", "skip", "move", "pause", "resume", "take", "put", "change",
    "increase", "decrease", "raise", "lower", "louder", "quieter", "unmute", "hide", "minimise", "minimize", "maximise", "maximize",
    "restart", "shut", "record", "click", "press", "type", "scroll", "copy", "paste", "download", "upload", "rename",
    "reply", "archive", "translate", "tab", "tabs", "window", "windows", "lights", "explain", "write", "draft", "summarise", "summarize", "list", "read",
    # a go-ahead to something just offered: "great, do it" must keep its tools
    "do", "go", "ahead", "yes", "yeah", "yep", "ok", "okay", "sure", "continue", "proceed",
    "గుర్తు", "చెప్పు", "చూడు", "పెట్టు", "తెరువు", "పంపు", "చెయ్యి", "చేయి", "ఆపు", "మూసెయ్",
    "बताओ", "दिखाओ", "खोलो", "भेजो", "लगाओ", "याद", "रोको", "बंद",
}
MAX_WORDS = 25


def is_chat(text: str) -> bool:
    """True only for a short remark with a feeling or thanks word and nothing that asks for an action or a lookup."""
    t = text or ""
    if "?" in t or "？" in t or not t.strip():
        return False
    words = textnorm.clean(t, "").split()
    if not words or len(words) > MAX_WORDS:
        return False
    if any(w in ASKS for w in words):
        return False
    if any(a in t for a in ("గుర్తు", "चाहिए")):
        return False
    return any(w in FEELING for w in words)
