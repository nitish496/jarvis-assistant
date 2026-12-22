"""Browse by reading and driving the page itself (Safari or Chrome, through their own scripting).

Why: the old browsing guessed. It slept a fixed four seconds, typed blind, and clicked by looking at a
screenshot (about five seconds, often wrong). Now the page is read exactly: its text, its links and its
boxes with names, and clicks and typing go to the element itself. Each action checks the result, and waits
for the page to show what is expected instead of sleeping.

Needs the browser's "Allow JavaScript from Apple Events" setting (Safari: Develop menu; Chrome: View > Developer).
"""
from __future__ import annotations

import asyncio
import json
import re
import time

from jarvis.tools import registry
from jarvis.tools.registry import Tool, ToolError, aq, register, schema
from jarvis.tools.riskwords import Risk

S = {"type": "string"}
BROWSERS = ("Safari", "Google Chrome")
NEEDS_SETTING = ("Turn on 'Allow JavaScript from Apple Events' in the browser's Develop or View > Developer menu, "
                 "then try again.")

# Injected into the page: gives every visible control a short number, and returns the list.
INDEX_JS = r"""(function(){
 var out=[],n=0;
 var sel='a[href],button,input:not([type=hidden]),textarea,select,[role=button],[role=link],[role=textbox],[contenteditable=true]';
 document.querySelectorAll('[data-jid]').forEach(function(e){e.removeAttribute('data-jid')});
 document.querySelectorAll(sel).forEach(function(e){
   var r=e.getBoundingClientRect(); if(r.width<2||r.height<2) return;
   var st=getComputedStyle(e); if(st.visibility==='hidden'||st.display==='none') return;
   n++; e.setAttribute('data-jid',String(n));
   var box=e.isContentEditable||e.tagName==='TEXTAREA'||(e.tagName==='INPUT'&&!/^(button|submit|reset|checkbox|radio|image|file|color|range)$/.test(e.type));
   var label=(e.getAttribute('aria-label')||e.getAttribute('placeholder')||e.getAttribute('title')||(box?e.getAttribute('name'):(e.innerText||e.textContent||e.value))||e.alt||'').replace(/\s+/g,' ').trim().slice(0,80);
   out.push({i:n,tag:e.tagName.toLowerCase(),label:label,kind:(e.isContentEditable||e.tagName==='TEXTAREA'||(e.tagName==='INPUT'&&/text|search|email|url|^$/.test(e.type)))?'box':'control'});
 });
 return JSON.stringify(out.slice(0,250));
})()"""
PAGE_JS = r"""(function(){return JSON.stringify({title:document.title,url:location.href,
 text:(document.body?document.body.innerText:'').replace(/\n{3,}/g,'\n\n').slice(0,6000)})})()"""


def _js_for(app: str, js: str) -> str:
    """AppleScript that runs js in the front tab of the browser and returns its text."""
    if app == "Safari":
        return f'tell application "Safari" to do JavaScript {aq(js)} in current tab of front window'
    return f'tell application "Google Chrome" to execute active tab of front window javascript {aq(js)}'


async def _front_browser() -> str:
    for app in BROWSERS:
        code, out = await registry.osa(f'if application "{app}" is running then return "{app}"', timeout=4)
        if code == 0 and out.strip() == app:
            # the frontmost browser wins, otherwise the first one that is running
            code2, front = await registry.osa('tell application "System Events" to get name of first process '
                                              'whose frontmost is true', timeout=4)
            return front.strip() if front.strip() in BROWSERS else app
    raise ToolError("No browser is open. Open Safari or Chrome first.")


async def _run_js(js: str) -> str:
    app = await _front_browser()
    code, out = await registry.osa(_js_for(app, js), timeout=12)
    if code != 0:
        if "Apple Events" in out or "turned off" in out.lower() or "-1743" in out:
            raise ToolError(NEEDS_SETTING)
        raise ToolError(f"The page did not answer: {out[:160]}")
    return out.strip()


async def browser_page() -> str:
    """The front page: its title, its address and the text a person can see."""
    data = json.loads(await _run_js(PAGE_JS))
    return f"{data['title']} ({data['url']})\n{data['text']}"


# A box's own text changes as it is typed into, so a box is named by its fixed attributes only (otherwise a click
# by number after typing would read as "the page changed"). INDEX_JS uses the same rule.
LABEL_JS = ("function(e){var box=e.isContentEditable||e.tagName==='TEXTAREA'||(e.tagName==='INPUT'&&"
            "!/^(button|submit|reset|checkbox|radio|image|file|color|range)$/.test(e.type));"
            "return (e.getAttribute('aria-label')||e.getAttribute('placeholder')||e.getAttribute('title')||"
            "(box?e.getAttribute('name'):(e.innerText||e.textContent||e.value))||e.alt||'').replace(/\\s+/g,' ').trim().slice(0,80);}")
# Clicks that send, buy, pay or delete must be asked about, like send_mail is (ALWAYS_ASK).
RISK = Risk("tweet|reply all|book|reserve|sign|accept|agree")
LAST_CONTROLS: dict[int, str] = {}          # number -> label, from the last browser_controls read


class SendUnclear(ToolError):
    """The text was typed and a send was tried, but the page does not show it went. Never type or send again blindly."""


def _not_mine() -> str:
    """Start of a script that clicks or types: it stops when the tab in front is Jarvis's own dashboard, where the
    questions are answered. Checked inside the page, so the tab cannot change in between."""
    from jarvis import config
    return (r"if(/^(127\.\d+\.\d+\.\d+|localhost|\[::1\]|0\.0\.0\.0)$/.test(location.hostname)&&"
            f"location.port==='{int(config.PORT)}')return 'self';")


def _refuse_self(res: str) -> None:
    if res == "self":
        raise ToolError("The tab in front is my own dashboard, and only he clicks or types there. Open the page he "
                        "meant first.")


def risky(label: str) -> bool:
    return bool(RISK.acts(label))


def _num(x) -> int:
    """A control's number as given by the model, or 0 when it is not a whole number."""
    try:
        return int(x or 0)
    except (TypeError, ValueError):
        return 0


def click_needs_ok(inp: dict) -> bool:
    """Ask before a click whose words look like send/buy/pay/delete. A click by number whose label was never read
    is asked about too, because its words are unknown."""
    if inp.get("index"):
        registry.gate()["controls"] = dict(LAST_CONTROLS)      # what the numbers mean now, for the question and the click
        label = LAST_CONTROLS.get(_num(inp["index"]))
        return not label or risky(label)            # no name (an icon button) is as unknown as never read
    return risky(inp.get("target", ""))


async def browser_controls() -> str:
    """Numbered list of the page's links, buttons and boxes, so a click can name one exactly."""
    items = json.loads(await _run_js(INDEX_JS))
    LAST_CONTROLS.clear()
    LAST_CONTROLS.update({int(x["i"]): str(x.get("label") or "") for x in items if "i" in x})
    if not items:
        return "This page has no links, buttons or boxes I can see yet."
    return "\n".join(f"{x['i']}. {x['kind']} {x['tag']}: {x['label'] or '(no name)'}" for x in items[:120])


async def browser_click(target: str = "", index: int = 0) -> str:
    """Click a control on the front page by its number from browser_controls, or by the words on it."""
    if index and not _num(index):
        raise ToolError(f"{index!r} is not a control number. Read the controls again and use a number from the list.")
    index = _num(index)
    if index:
        # Numbers are given out again whenever the page is read or changes, so check that number N is still the
        # control the user was (or was not) asked about before clicking it.
        g = registry.gate()
        asked = g.get("controls", LAST_CONTROLS)
        if g.get("approved") and asked != LAST_CONTROLS:
            raise ToolError("The page's controls were read again while he was answering, so that number may be a different "
                            "button now, and I clicked nothing. Read the controls again and use the new number.")
        expected = asked.get(index)
        js = (f"(function(){{{_not_mine()}var e=document.querySelector('[data-jid=\"{int(index)}\"]');"
              f"if(!e)return 'missing';var lab=({LABEL_JS})(e);var want={json.dumps(expected)};"
              "if(want!==null&&lab!==want)return 'changed';"
              f"var act={RISK.js()},had={json.dumps((expected or '').lower())};"
              "if(act(lab,had).length||act(e.title,had).length)return 'risky:'+(lab||e.title);"
              "e.scrollIntoView({block:'center'});e.click();return 'clicked';})()")
    else:
        want = re.sub(r"\s+", " ", target.lower()).strip()
        if not want:
            raise ToolError("Say what to click.")
        js = (f"(function(){{{_not_mine()}var w={json.dumps(want)};var best=null,score=0;"
              "document.querySelectorAll('a[href],button,input,[role=button],[role=link]').forEach(function(e){"
              "var r=e.getBoundingClientRect();if(r.width<2)return;"
              "var t=((e.getAttribute('aria-label')||'')+' '+(e.innerText||'')+' '+(e.value||'')+' '+(e.title||'')).toLowerCase().replace(/\\s+/g,' ').trim();"
              "var s=t===w?3:(t.indexOf(w)>=0?2:0);if(s>score){score=s;best=e;}});"
              "if(!best)return 'missing';"
              "var lab=((best.getAttribute('aria-label')||'')+' '+(best.innerText||'')+' '+(best.value||'')+' '+(best.title||'')+' '+(best.getAttribute('alt')||'')+' '+(best.getAttribute('placeholder')||'')).replace(/\\s+/g,' ').trim();"
              f"var act={RISK.js()},had={json.dumps(want if risky(want) else '')};"
              "if([best.getAttribute('aria-label'),best.innerText,best.value,best.title,best.getAttribute('alt'),"
              "best.getAttribute('placeholder')].some(function(x){return act(x,had).length;}))return 'risky:'+lab.slice(0,60);"
              "best.scrollIntoView({block:'center'});best.click();return 'clicked';})()")
    res = await _run_js(js)
    _refuse_self(res)
    if res == "missing":
        raise ToolError(f"I could not find {target or 'number ' + str(index)} on the page. Read the controls again.")
    if res == "changed":
        LAST_CONTROLS.clear()
        raise ToolError("The page changed since its controls were read, so that number may be a different button now. "
                        "Read the controls again.")
    if str(res).startswith("risky:"):
        raise ToolError(f"The closest match is '{res[6:]}', which sends, buys or deletes. Click it by that exact name "
                        "so the user is asked first.")
    return f"Clicked {(expected if index else target) or 'number ' + str(index)}."


def _click_summary(i: dict) -> str:
    """Names what will be clicked: with a number that is the control it stands for, whatever else was said."""
    if i.get("index"):
        n = _num(i["index"])
        label = registry.gate().get("controls", LAST_CONTROLS).get(n)
        return f"Clicking {label or f'number {n} on the page, which has no name I could read'}"
    return f"Clicking {i.get('target') or 'on the page'}"


# Words in a box's description that say nothing about which box it is.
_BOX_FILLER = {"box", "field", "the", "a", "an", "text", "input", "bar", "main", "on", "in", "to", "of", "page", "this"}


async def browser_type(text: str, box: str = "", send: bool = False) -> str:
    """Type into a box on the front page (named by its words, or the main box), and optionally send it."""
    want = " ".join(w for w in re.split(r"[\s_.,:;'\"()\[\]/-]+", (box or "").lower()) if w and w not in _BOX_FILLER)
    # A named box is the one whose own words hold the whole name, else all of its words. A name that is only the site
    # ("ChatGPT" on chatgpt.com, whose box says "Ask anything") means the main box. Otherwise nothing is typed: the
    # lowest box may be a message to somebody.
    js = (f"(function(){{{_not_mine()}var w={json.dumps(want)};var boxes=[];"
          "document.querySelectorAll('textarea,input:not([type=hidden]),[contenteditable=true],[role=textbox]').forEach(function(e){"
          "if(e.tagName==='INPUT'&&/^(button|submit|reset|checkbox|radio|image|file|color|range)$/.test(e.type))return;"
          "if(e.disabled||e.readOnly)return;"
          "var r=e.getBoundingClientRect();if(r.width<20||r.height<8)return;boxes.push(e);});"
          "document.querySelectorAll('[data-jtyped]').forEach(function(e){e.removeAttribute('data-jtyped')});"
          "if(!boxes.length)return 'nobox';var pick=null;"
          "var name=function(e){var l=e.labels&&e.labels[0]?(e.labels[0].innerText||''):'';"
          "return ((e.getAttribute('aria-label')||'')+' '+(e.getAttribute('placeholder')||'')+' '+(e.getAttribute('data-placeholder')||'')+' '+"
          "(e.getAttribute('title')||'')+' '+(e.getAttribute('name')||'')+' '+l).replace(/\\s+/g,' ').trim();};"
          "if(w){var ws=w.split(' ');var low=function(e){return name(e).toLowerCase();};"
          "pick=boxes.find(function(e){return low(e).indexOf(w)>=0;})||"
          "boxes.find(function(e){var t=low(e);return ws.every(function(x){return t.indexOf(x)>=0;});});"
          "if(!pick&&!ws.every(function(x){return location.hostname.toLowerCase().indexOf(x)>=0;}))"
          "return 'nonamed:'+boxes.map(function(e){return name(e).slice(0,40)||'(no name)';}).slice(0,8).join(', ');}"
          "if(!pick){boxes.sort(function(a,b){return b.getBoundingClientRect().bottom-a.getBoundingClientRect().bottom;});pick=boxes[0];}"
          "pick.focus();var v=" + json.dumps(text) + ";"
          "if(pick.isContentEditable){pick.innerText=v;}"
          "else if(pick instanceof HTMLTextAreaElement||pick instanceof HTMLInputElement){"
          "var proto=pick instanceof HTMLTextAreaElement?HTMLTextAreaElement.prototype:HTMLInputElement.prototype;"
          "Object.getOwnPropertyDescriptor(proto,'value').set.call(pick,v);}"
          "else{return 'notabox';}"
          "pick.setAttribute('data-jtyped','1');"
          "pick.dispatchEvent(new Event('input',{bubbles:true}));pick.dispatchEvent(new Event('change',{bubbles:true}));"
          "return 'typed';})()")
    res = await _run_js(js)
    _refuse_self(res)
    if str(res).startswith("nonamed:"):
        raise ToolError(f"This page has no box called {box}, so I typed nothing. Its boxes: {res[8:]}. Use one of those "
                        "names, or leave box empty for the main one.")
    if res == "nobox":
        raise ToolError("I cannot see a box to type in on this page.")
    if res == "notabox":
        raise ToolError("That box does not take typing from the page. Click it and use type_text instead.")
    if not send:
        await _run_js("(function(){document.querySelectorAll('[data-jtyped]').forEach(function(e){"
                      "e.removeAttribute('data-jtyped')});return 'ok';})()")
        return "Typed it into the box. Not sent yet."
    # Synthetic Enter key events are ignored by most pages, so submit the box's own form, or press a send button
    # right next to the box (never one elsewhere on the page). Keys are the last resort. The search widens one level
    # at a time, and within a level takes the matching button closest after the box (else closest before it), so a
    # toolbar's button further up the page is not pressed. "Search" counts only when the box is a search box.
    press = ("(function(){var e=document.querySelector('[data-jtyped]');if(!e)return 'none';"
             "if(e.form&&e.form.requestSubmit){e.form.requestSubmit();return 'form';}"
             "var srch=e.type==='search'||e.getAttribute('role')==='searchbox'||"
             "/search/i.test((e.getAttribute('aria-label')||'')+' '+(e.getAttribute('placeholder')||''));"
             "var re=srch?/\\b(send|submit|search|ask)\\b/:/\\b(send|submit|ask)\\b/;"
             "var b=null,p=e.parentElement;"
             "for(var d=0;p&&d<4&&!b;d++,p=p.parentElement){"
             "var c=Array.from(p.querySelectorAll('button,[role=button],input[type=submit]')).filter(function(x){"
             "var t=((x.getAttribute('aria-label')||'')+' '+(x.innerText||x.textContent||'')+' '+(x.value||'')+' '+(x.title||'')).toLowerCase();"
             "return re.test(t)&&!x.disabled;});"
             "if(c.length){var a=c.filter(function(x){return e.compareDocumentPosition(x)&Node.DOCUMENT_POSITION_FOLLOWING;});"
             "b=a.length?a[0]:c[c.length-1];}}"
             "if(b){b.click();return 'button';}"
             "['keydown','keypress','keyup'].forEach(function(t){e.dispatchEvent(new KeyboardEvent(t,{key:'Enter',code:'Enter',keyCode:13,which:13,bubbles:true}))});"
             "return 'keys';})()")
    try:
        return await _press_and_check(press)
    except SendUnclear:
        raise
    except ToolError as e:
        # Anything going wrong after the press (the page moved on, stopped answering) leaves it unknown whether it
        # went: never a plain error, or a caller would type and send it again.
        raise SendUnclear(f"Typed it and pressed send, but then the page did not answer ({str(e)[:80]}), so I cannot "
                          "tell whether it was sent. Look at the page before doing anything else.") from e


async def _press_and_check(press: str) -> str:
    how = await _run_js(press)
    if how == "none":
        # The page drew the box again before the press, so nothing was pressed: not sent. The text may or may not
        # still be in the new box, so it is not typed again blindly either.
        raise SendUnclear("Typed it, but the page redrew the box before I could press send, so it was not sent. "
                          "Look at the page before typing it again.")
    check = ("(function(){var e=document.querySelector('[data-jtyped]');"
             "if(!e)return 'gone';var v=e.isContentEditable?e.innerText:e.value;"
             "return (v||'').trim()?'still':'cleared';})()")
    after = "still"
    for _ in range(6):                                   # pages clear the box a moment after sending
        await asyncio.sleep(0.25)
        after = await _run_js(check)
        if after in ("gone", "cleared"):
            break
    try:
        await _run_js("(function(){document.querySelectorAll('[data-jtyped]').forEach(function(e){"
                      "e.removeAttribute('data-jtyped')});return 'ok';})()")
    except ToolError:
        pass                                             # only tidying: the answer is already known
    if after in ("gone", "cleared"):
        return "Typed it and sent it."
    raise SendUnclear("Typed it, but I cannot tell whether it was sent: the text is still in the box. Look at the "
                      "page before doing anything else, so it is not sent twice.")


async def wait_for(text: str, seconds: int = 10) -> str:
    """Wait until the words show on the front page (instead of guessing with a fixed pause)."""
    want = text.lower().strip()
    limit = max(1, min(30, int(seconds)))
    end = time.monotonic() + limit
    while True:
        page = json.loads(await _run_js(PAGE_JS))
        if want and want in page["text"].lower():
            return f"Found {text} on the page."
        if time.monotonic() >= end:
            break
        await asyncio.sleep(0.5)
    raise ToolError(f"{text} did not appear on the page in {limit} seconds.")


register(Tool("browser_page", "Read the page open in the browser: its title, address and the visible text. Use this "
              "to read a site, check an answer, or find out what is on the page.", schema(), "Web", 1, browser_page,
              lambda i: "Reading the page"))
register(Tool("browser_controls", "List the numbered links, buttons and text boxes on the page in the browser, so "
              "browser_click and browser_type can name one exactly.", schema(), "Web", 1, browser_controls,
              lambda i: "Looking at the page's controls"))
register(Tool("browser_click", "Click something on the page in the browser: by its number from browser_controls, or by "
              "its visible words. Clicks that buy, send, pay or delete ask the user first.",
              schema({"target": S, "index": {"type": "integer"}}), "Web", 2, browser_click,
              _click_summary, ask=click_needs_ok))



def _type_summary(i: dict) -> str:
    """What the action does, in the words the permission question uses: a send says it sends, and what."""
    box = i.get("box") or "the main box"
    if i.get("send"):
        text = str(i.get("text", ""))
        return f"Send '{text[:120]}{'…' if len(text) > 120 else ''}' from {box} on the page"
    return f"Typing on the page into {box}"


register(Tool("browser_type", "Type into a box on the page in the browser (named by its words, or leave empty for the "
              "main box). send=true sends it; that asks the user first.",
              schema({"text": S, "box": S, "send": {"type": "boolean"}}, ["text"]), "Web", 2, browser_type,
              _type_summary, ask=lambda i: bool(i.get("send"))))
register(Tool("wait_for", "Wait until some words appear on the page in the browser (up to N seconds). Use after clicking "
              "or sending, instead of waiting a fixed time.",
              schema({"text": S, "seconds": {"type": "integer"}}, ["text"]), "Web", 1, wait_for,
              lambda i: f"Waiting for {i.get('text', '')}"))
