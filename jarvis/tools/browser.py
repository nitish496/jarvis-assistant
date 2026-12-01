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

from jarvis.tools import registry
from jarvis.tools.registry import Tool, ToolError, aq, register, schema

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
   var label=(e.getAttribute('aria-label')||e.getAttribute('placeholder')||e.getAttribute('title')||e.innerText||e.value||e.alt||'').replace(/\s+/g,' ').trim().slice(0,80);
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


async def browser_controls() -> str:
    """Numbered list of the page's links, buttons and boxes, so a click can name one exactly."""
    items = json.loads(await _run_js(INDEX_JS))
    if not items:
        return "This page has no links, buttons or boxes I can see yet."
    return "\n".join(f"{x['i']}. {x['kind']} {x['tag']}: {x['label'] or '(no name)'}" for x in items[:120])


async def browser_click(target: str = "", index: int = 0) -> str:
    """Click a control on the front page by its number from browser_controls, or by the words on it."""
    if index:
        js = (f"(function(){{var e=document.querySelector('[data-jid=\"{int(index)}\"]');"
              "if(!e)return 'missing';e.scrollIntoView({block:'center'});e.click();return 'clicked';})()")
    else:
        want = re.sub(r"\s+", " ", target.lower()).strip()
        if not want:
            raise ToolError("Say what to click.")
        js = (f"(function(){{var w={json.dumps(want)};var best=null,score=0;"
              "document.querySelectorAll('a[href],button,input,[role=button],[role=link]').forEach(function(e){"
              "var r=e.getBoundingClientRect();if(r.width<2)return;"
              "var t=((e.getAttribute('aria-label')||'')+' '+(e.innerText||'')+' '+(e.value||'')+' '+(e.title||'')).toLowerCase().replace(/\\s+/g,' ');"
              "var s=t===w?3:(t.indexOf(w)>=0?2:0);if(s>score){score=s;best=e;}});"
              "if(!best)return 'missing';best.scrollIntoView({block:'center'});best.click();return 'clicked';})()")
    res = await _run_js(js)
    if res == "missing":
        raise ToolError(f"I could not find {target or 'number ' + str(index)} on the page. Read the controls again.")
    return f"Clicked {target or 'number ' + str(index)}."


async def browser_type(text: str, box: str = "", send: bool = False) -> str:
    """Type into a box on the front page (named by its words, or the main box), and optionally press Enter."""
    want = re.sub(r"\s+", " ", (box or "").lower()).strip()
    js = (f"(function(){{var w={json.dumps(want)};var boxes=[];"
          "document.querySelectorAll('textarea,input:not([type=hidden]),[contenteditable=true],[role=textbox]').forEach(function(e){"
          "var r=e.getBoundingClientRect();if(r.width<20||r.height<8)return;boxes.push(e);});"
          "if(!boxes.length)return 'nobox';var pick=null;"
          "if(w){pick=boxes.find(function(e){var t=((e.getAttribute('aria-label')||'')+' '+(e.placeholder||'')+' '+(e.name||'')).toLowerCase();return t.indexOf(w)>=0;});}"
          "if(!pick){boxes.sort(function(a,b){return b.getBoundingClientRect().bottom-a.getBoundingClientRect().bottom;});pick=boxes[0];}"
          "pick.focus();if(pick.isContentEditable){pick.innerText=" + json.dumps(text) + ";}else{"
          "var p=Object.getOwnPropertyDescriptor(window.HTMLTextAreaElement.prototype,'value')||Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype,'value');"
          "p.set.call(pick," + json.dumps(text) + ");}"
          "pick.dispatchEvent(new Event('input',{bubbles:true}));return 'typed';})()")
    res = await _run_js(js)
    if res == "nobox":
        raise ToolError("I cannot see a box to type in on this page.")
    if send:
        press = ("(function(){var e=document.activeElement;if(!e)return 'none';"
                 "['keydown','keypress','keyup'].forEach(function(t){e.dispatchEvent(new KeyboardEvent(t,{key:'Enter',code:'Enter',keyCode:13,which:13,bubbles:true}))});"
                 "return 'sent';})()")
        await _run_js(press)
        return "Typed it and sent it."
    return "Typed it into the box. Not sent yet."


async def wait_for(text: str, seconds: int = 10) -> str:
    """Wait until the words show on the front page (instead of guessing with a fixed pause)."""
    want = text.lower().strip()
    limit = max(1, min(30, int(seconds)))
    for _ in range(limit * 2):
        page = json.loads(await _run_js(PAGE_JS))
        if want and want in page["text"].lower():
            return f"Found {text} on the page."
        await asyncio.sleep(0.5)
    raise ToolError(f"{text} did not appear on the page in {limit} seconds.")


register(Tool("browser_page", "Read the page open in the browser: its title, address and the visible text. Use this "
              "to read a site, check an answer, or find out what is on the page.", schema(), "Web", 1, browser_page,
              lambda i: "Reading the page"))
register(Tool("browser_controls", "List the numbered links, buttons and text boxes on the page in the browser, so "
              "browser_click and browser_type can name one exactly.", schema(), "Web", 1, browser_controls,
              lambda i: "Looking at the page's controls"))
register(Tool("browser_click", "Click something on the page in the browser: by its number from browser_controls, or by "
              "its visible words. Clicks that buy, send, pay or delete still need the user's OK on the page.",
              schema({"target": S, "index": {"type": "integer"}}), "Web", 2, browser_click,
              lambda i: f"Clicking {i.get('target') or 'on the page'}"))
register(Tool("browser_type", "Type into a box on the page in the browser (named by its words, or leave empty for the "
              "main box). send=true presses Enter; that asks the user first.",
              schema({"text": S, "box": S, "send": {"type": "boolean"}}, ["text"]), "Web", 2, browser_type,
              lambda i: f"Typing on the page into {i.get('box') or 'the box'}", ask=lambda i: bool(i.get("send"))))
register(Tool("wait_for", "Wait until some words appear on the page in the browser (up to N seconds). Use after clicking "
              "or sending, instead of waiting a fixed time.",
              schema({"text": S, "seconds": {"type": "integer"}}, ["text"]), "Web", 1, wait_for,
              lambda i: f"Waiting for {i.get('text', '')}"))
