"""The words on a button that sends, pays, deletes or gives permission: one list for the screen, the page in the browser
and the phone, so they cannot drift apart. Each of those adds a few words of its own.

A word counts when the text reads like a button ("Place order", "Proceed to pay"). In the title of a video, a mail or a
search result ("How to install Python on Mac", "Your order has shipped") it does nothing: a click only opens it.
"""
from __future__ import annotations

import re

# Macs set to English (India) or (UK) say Bin, not Trash.
BIN = r"(?:move|put) (?:\w+ ){0,3}?(?:to|in) (?:the )?bin|empty (?:the )?bin"
_RIDE = r"rides?|autos?|cabs?|taxis?|bikes?|moto|cars?|uber\w*|ola"
# "Book ride" and "Request ride" order it and pay. (Not "Book club", which is a chat.)
RIDES = (rf"book (?:(?:an?|any|my|your|the) )?(?:now|{_RIDE}|mini|sedan|suv|parcel|tickets?|seats?|slots?|tables?|"
         rf"rooms?|appointments?)|request (?:(?:an?|any|my|your|the) )?(?:{_RIDE}|pickup)")
# Written so that both Python and the page's JavaScript can use it.
WORDS = (r"send|pay|payment|buy|purchase|order|checkout|check out|delete|remove|trash|discard|confirm|submit|post|publish|"
         r"unsubscribe|subscribe|transfer|donate|erase|allow|approve|authori[sz]e|grant|" + BIN + "|" + RIDES)

# What may stand before the word on a button: "Yes, delete", "Agree and pay", "Continue to payment", "Place your order".
_LEAD = (r"(?:(?:yes|ok|okay|please|click|tap|swipe|slide|continue|proceed|go|agree|accept|save|review|and|to|now|"
         r"permanently|place(?: (?:my|your|the|an?))?)[^a-z0-9]+)*")
_SENTENCE = r"\b(?:how|why|what|when|where|who|has|have|had|is|are|was|were)\b"
# In the middle of a long button: "I understand, permanently delete this repository", "Leave group and delete all messages".
# After a comma or "and", and then about one thing ("this", "my", "all") or in his own voice ("I ...", "Yes, ..."): so
# "Insert and Delete Operations in C" stays a title.
_JOINED = (r"(?:,|&|\b(?:and|then|(?:want|wish|agree|ready|like|continue|proceed) to))\s*"
           r"(?:(?:\w+ly|also|then|(?:want|wish|agree|would like|like) to)\s+)*")
_ONE_THING = r"\s+(?:this|these|that|those|my|all|the|it|them|everything|their|his|her|your (?:account|data|profile))\b"
_HIS_VOICE = r"^\W*(?:i|yes|ok|okay|sure)\b.*"
_ASKED = r"^\W*(?:how|why|what|when|where|who|is|are|does|do|can|should)\b"
_PARTS = r"\s[-–—|:·]\s|:\s"                 # "Empty Room - Post Malone"
_MONEY = r"[₹$€£]|\brs\b"
SHORT = 4                                    # words: a longer text is a title, unless it starts or ends as a button does


class Risk:
    """One surface's words: the shared ones and its own."""

    def __init__(self, more: str = "") -> None:
        self.words = WORDS + (f"|{more}" if more else "")
        self.any = re.compile(rf"\b(?:{self.words})\b", re.I)
        self._begins = re.compile(rf"^[^a-z0-9]*{_LEAD}(?:{self.words})\b", re.I)
        self._joined = re.compile(rf"{_JOINED}(?:{self.words}){_ONE_THING}|{_HIS_VOICE}{_JOINED}(?:{self.words})\b", re.I)
        self._ends = re.compile(rf"\b(?:{self.words})(?: now)?[^a-z0-9]*$", re.I)

    def found(self, text: str) -> list[str]:
        """Every such word in the text, wherever it stands."""
        return [" ".join(w.lower().split()) for w in self.any.findall(text or "")]

    def acts(self, text: str, item: bool = False) -> list[str]:
        """The words that make this text a button that does something; none when it reads like a title. item: he asked
        for a thing in a list (the first video), so only a text as short as a button is taken for one."""
        text = " ".join(str(text or "").split())
        got = self.found(text)
        if not got:
            return []
        n, begins = len(re.findall(r"[^\W_]+", text)), bool(self._begins.search(text))
        if item:
            return got if n <= (3 if begins else 2) else []
        if begins or self.joined(text):
            return got
        if re.search(_SENTENCE, text, re.I):
            return []
        if self._ends.search(text) or re.search(_MONEY, text, re.I):
            return got
        return got if n <= SHORT and not re.search(_PARTS, text) else []

    def joined(self, text: str) -> bool:
        """"Leave the group and delete all messages": told to do it, not the name of something."""
        return bool(self._joined.search(str(text or ""))) and not re.search(_ASKED, str(text), re.I)

    def js(self) -> str:
        """acts() and what the question already covers, as a JavaScript function (text, covered) -> the new words."""
        return ("(function(t,c){t=(t||'').replace(/\\s+/g,' ').trim().toLowerCase();"
                f"var g=t.match(/\\b({self.words})\\b/g)||[];"
                "g=g.filter(function(w){return (' '+c+' ').search(new RegExp('[^a-z0-9]'+w+'[^a-z0-9]'))<0;});"
                "if(!g.length)return g;"
                f"if(/^[^a-z0-9]*{_LEAD}(?:{self.words})\\b/.test(t))return g;"
                f"if(!/{_ASKED}/.test(t)&&/{self._joined.pattern}/.test(t))return g;"
                f"if(/{_SENTENCE}/.test(t))return [];"
                f"if(/\\b(?:{self.words})(?: now)?[^a-z0-9]*$/.test(t)||/{_MONEY}/.test(t))return g;"
                f"return (t.match(/[\\p{{L}}\\p{{M}}\\p{{N}}]+/gu)||[]).length<={SHORT}&&!/{_PARTS}/.test(t)?g:[];}})")


def new(words: list[str], shown: str) -> list[str]:
    """The words that what he was asked did not have."""
    shown = " ".join(str(shown or "").lower().split())
    return [w for w in words if not re.search(rf"\b{re.escape(w)}\b", shown)]


# ---------------------------------------------------------------- a click described in words
_ITEM = (r"(?:videos?|songs?|tracks?|e?-?mails?|messages?|chats?|results?|articles?|posts?|episodes?|movies?|playlists?|"
         r"albums?|links?|stor(?:y|ies)|headlines?|news|photos?|pictures?|files?|documents?|conversations?|threads?|reels?)")
_ORDER = (r"(?:first|second|third|fourth|fifth|sixth|\d+(?:st|nd|rd|th)|last|latest|newest|oldest|top|bottom|next|previous)")
_CONTROL = re.compile(r"\b(?:button|icon|key|option|menu|checkbox|toggle|switch|tab|box|field|bar|dialog|prompt)\b", re.I)
_BESIDE = re.compile(r"\b(?:next to|beside|near|under|below|above|inside|to the (?:left|right) of)\b", re.I)
_CALLED = re.compile(rf"^(?:(?:the|a|an|that|this|my) )?(?:{_ORDER} )?(?:\w+ )?{_ITEM}"
                     r"(?: (?:called|titled|named|about|saying|with the (?:title|subject)))?[:,]? (.+)$", re.I)
_THEN_ITEM = re.compile(rf"^(?:(?:the|a|an|that|this|my) )?(.+) {_ITEM}$", re.I)
_QUOTED = re.compile(r'["\u201c]([^"\u201d]{1,200})["\u201d]')


def request(target: str, exact_text: str = "") -> tuple[str, str, bool]:
    """A click as he asked for it: (the description, the title or label in it, whether it is a thing in a list)."""
    said = " ".join(str(target or "").split())
    title = " ".join(str(exact_text or "").split())
    if not title and (q := _QUOTED.search(said)):
        title = q.group(1)
    if title:
        said = " ".join(re.sub(re.escape(title), " ", said, flags=re.I).replace('""', " ").split())
    pointed = bool(re.search(rf"\b{_ORDER} (?:\w+ )?{_ITEM}\b", said, re.I))
    plain = not _CONTROL.search(said) and not _BESIDE.search(said)
    if plain and not title and not pointed:
        for shape in (_CALLED, _THEN_ITEM):
            m = shape.match(said)
            if m and len(m.group(1).split()) >= 3:
                title = m.group(1)
                said = said.replace(title, " ")
                break
    return said, title, plain and bool(re.search(rf"\b{_ITEM}\b", said, re.I)) and (pointed or bool(title))


def click_acts(risk: Risk, target: str, exact_text: str = "") -> list[str]:
    """The words in a click's description that say it sends, pays or deletes."""
    said, title, item = request(target, exact_text)
    strict = bool(title) or item or _CONTROL.search(said) or _BESIDE.search(said)
    whole = risk.found(target) if not exact_text and not _QUOTED.search(str(target)) and risk.joined(target) else []
    return (risk.found(said) if strict else risk.acts(said)) + risk.acts(title, item and not risk.found(said)) + whole
