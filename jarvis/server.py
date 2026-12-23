"""Jarvis dashboard server: static page + WebSocket mirror of every hub event.

Public API:
    runner = await start_server()     # aiohttp AppRunner, bound to config.HOST:config.PORT
    await stop_server(runner)
"""
from __future__ import annotations

import os
import asyncio
import json
import time
import uuid
from pathlib import Path
from typing import Optional

import aiohttp
from aiohttp import web

from . import config, light
from .core import hub, keep

WEB_DIR = Path(__file__).resolve().parent / "web"
NO_CACHE = {"Cache-Control": "no-store"}
STATS_INTERVAL = 5.0


# ------------------------------------------------------------------ tasks (lazy import + fallback)
class _MemTasks:
    """In-memory stand-in with the same four functions as jarvis/tasks.py."""

    def __init__(self) -> None:
        self.items: list[dict] = []
        self.next_id = 1

    def _emit(self) -> None:
        hub.emit("tasks", tasks=self.list_tasks())

    def list_tasks(self) -> list[dict]:
        return [dict(t) for t in self.items]

    def add_task(self, title: str, due=None) -> dict:
        t = {"id": self.next_id, "title": title, "done": False, "due": due, "created": time.time()}
        self.next_id += 1
        self.items.append(t)
        self._emit()
        return dict(t)

    def set_done(self, task_id, done: bool = True) -> bool:
        for t in self.items:
            if str(t["id"]) == str(task_id):
                t["done"] = bool(done)
                self._emit()
                return True
        return False

    def delete_task(self, task_id) -> bool:
        n = len(self.items)
        self.items = [t for t in self.items if str(t["id"]) != str(task_id)]
        if len(self.items) != n:
            self._emit()
            return True
        return False


_mem = _MemTasks()


def _tasks_mod():
    try:
        from . import tasks  # type: ignore
        for n in ("list_tasks", "add_task", "set_done", "delete_task"):
            if not hasattr(tasks, n):
                return _mem
        return tasks
    except ImportError:
        return _mem


def _list_tasks() -> list[dict]:
    try:
        return list(_tasks_mod().list_tasks())
    except Exception as e:
        print(f"[server] list_tasks failed: {e!r}")
        return []


# ------------------------------------------------------------------ stats (lazy import + fallback)
def _fallback_stats() -> dict:
    import psutil
    vm = psutil.virtual_memory()
    try:
        b = psutil.sensors_battery()
    except Exception:
        b = None
    du = psutil.disk_usage("/")
    return {"cpu_percent": psutil.cpu_percent(interval=None),
            "memory_percent": vm.percent,
            "memory_used_gb": round(vm.used / 1e9, 1),
            "memory_total_gb": round(vm.total / 1e9, 1),
            "battery_percent": b.percent if b else None,
            "battery_charging": b.power_plugged if b else None,
            "disk_percent": du.percent,
            "disk_free_gb": round(du.free / 1e9, 1)}


def _get_stats() -> dict:
    try:
        from .tools.system import get_stats  # type: ignore
        return get_stats()
    except ImportError:
        pass
    except Exception as e:
        print(f"[server] get_stats failed, using fallback: {e!r}")
    try:
        return _fallback_stats()
    except Exception as e:
        print(f"[server] fallback stats failed: {e!r}")
        return {}


# ------------------------------------------------------------------ server state
class _State:
    def __init__(self) -> None:
        self.clients: set[web.WebSocketResponse] = set()
        self.joining: dict[web.WebSocketResponse, list[str]] = {}   # still being sent the snapshot: events for after it
        self.ptt: set[web.WebSocketResponse] = set()                # pages holding push-to-talk down
        self.unsubscribe = None
        self.stats_task: Optional[asyncio.Task] = None
        self.last_stats: dict = {}


def _origin_ok(request: web.Request) -> bool:
    origin = request.headers.get("Origin")
    if origin is None:
        return True
    return origin in (f"http://127.0.0.1:{config.PORT}", f"http://localhost:{config.PORT}")


def _host_ok(request: web.Request) -> bool:
    """Only this Mac's own names. A web page that re-points its own domain at 127.0.0.1 (DNS rebinding) still sends
    its own name as Host, so it is refused here before any route runs."""
    return request.host in (f"127.0.0.1:{config.PORT}", f"localhost:{config.PORT}")


@web.middleware
async def _only_this_mac(request: web.Request, handler):
    if not _host_ok(request):
        return web.json_response({"ok": False, "error": "wrong host"}, status=403)
    return await handler(request)


async def _no_framing(request: web.Request, response: web.StreamResponse) -> None:
    """No page may show the dashboard inside a frame, where a click meant for that page could land on Allow. The app
    window and the notch open these pages directly, so this does not touch them."""
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Content-Security-Policy"] = "frame-ancestors 'none'"


async def _send(ws: web.WebSocketResponse, payload: dict) -> None:
    try:
        await ws.send_str(json.dumps(payload, default=str))
    except Exception:
        pass


def _make_app() -> web.Application:
    st = _State()

    def broadcast(ev: dict) -> None:
        if not st.clients and not st.joining:
            return
        text = json.dumps(ev, default=str)
        for early in st.joining.values():
            early.append(text)
        for ws in list(st.clients):
            if ws.closed:
                st.clients.discard(ws)
                continue
            keep(asyncio.ensure_future(_safe_send(ws, text)))

    async def _safe_send(ws, text):
        try:
            await ws.send_str(text)
        except Exception:
            st.clients.discard(ws)

    async def stats_loop() -> None:
        while True:
            if st.clients:
                stats = await asyncio.get_running_loop().run_in_executor(None, _get_stats)
                st.last_stats = stats
                try:
                    from . import reminders
                    nxt = reminders.next_pending()
                except Exception:
                    nxt = None
                from . import mailwatch
                broadcast({"type": "stats", **stats, "light": light.on(), "next_reminder": nxt, "mail_needing": mailwatch.needing,
                           "focus": __import__("jarvis.autopilot", fromlist=["focusing"]).focusing(),
                           "online": __import__("jarvis.netwatch", fromlist=["online"]).online})
            await asyncio.sleep(STATS_INTERVAL)

    async def on_startup(app: web.Application) -> None:
        st.unsubscribe = hub.subscribe(broadcast)
        st.stats_task = asyncio.ensure_future(stats_loop())

    async def on_cleanup(app: web.Application) -> None:
        if st.unsubscribe:
            st.unsubscribe()
        if st.stats_task:
            st.stats_task.cancel()
        for ws in list(st.clients):
            await ws.close()

    async def index(request: web.Request) -> web.StreamResponse:
        return web.FileResponse(WEB_DIR / "index.html", headers=NO_CACHE)

    async def health(request: web.Request) -> web.Response:
        return web.json_response({"ok": True, "state": hub.state}, headers=NO_CACHE)

    async def static(request: web.Request) -> web.StreamResponse:
        name = request.match_info["name"]
        p = (WEB_DIR / name).resolve()
        if WEB_DIR.resolve() not in p.parents or not p.is_file():
            raise web.HTTPNotFound()
        return web.FileResponse(p, headers=NO_CACHE)

    async def ws_handler(request: web.Request) -> web.StreamResponse:
        if not _origin_ok(request):
            raise web.HTTPForbidden(text="bad origin")
        ws = web.WebSocketResponse(heartbeat=20)
        await ws.prepare(request)
        loop = asyncio.get_running_loop()
        from jarvis import suggestions, theme
        stats = st.last_stats or await loop.run_in_executor(None, _get_stats)
        # The snapshot is taken only now, and from this moment every event is kept for this page and sent after it:
        # nothing (a permission question) can fall between the two.
        early = st.joining[ws] = []
        snap = {"type": "snapshot", **hub.snapshot(), "tasks": _list_tasks(), "jobs": _list_jobs(), "prepared": _list_prepared(), "status": _status(), "accent": theme.current(),
                "stats": stats, "suggestions": suggestions.open_items(), "proactive": suggestions.proactive(), "light": light.on()}
        try:
            await _send(ws, snap)
        finally:
            st.joining.pop(ws, None)
        st.clients.add(ws)
        for text in early:
            keep(asyncio.ensure_future(_safe_send(ws, text)))
        try:
            async for msg in ws:
                if msg.type == aiohttp.WSMsgType.TEXT:
                    try:
                        data = json.loads(msg.data)
                        if isinstance(data, dict):
                            if data.get("type") == "ptt":
                                (st.ptt.add if data.get("down") else st.ptt.discard)(ws)
                            _handle(data)
                    except Exception as e:
                        print(f"[server] bad client message: {e!r}")
                elif msg.type == aiohttp.WSMsgType.ERROR:
                    break
        finally:
            st.clients.discard(ws)
            if ws in st.ptt:                         # it went away with the button held: no "up" will ever come
                st.ptt.discard(ws)
                if not st.ptt:
                    hub.emit("ptt", down=False)
        return ws

    app = web.Application(middlewares=[_only_this_mac])
    app.on_response_prepare.append(_no_framing)      # every answer: pages, files, errors
    app.on_startup.append(on_startup)
    app.on_cleanup.append(on_cleanup)
    app.router.add_get("/", index)
    app.router.add_get("/api/health", health)
    async def upload(request: web.Request) -> web.Response:
        """Files dropped or pasted onto the chat: saved on this Mac, the paths go back to the page."""
        if not _local_only(request):
            return web.json_response({"ok": False, "error": "bad origin"}, status=403)
        folder = config.DATA_DIR / "uploads"
        folder.mkdir(exist_ok=True)
        loop = asyncio.get_running_loop()
        paths = []
        async for part in (await request.multipart()):
            if not part.filename:
                continue
            name = os.path.basename(part.filename).replace("/", "_") or "file"
            dest = folder / f"{int(time.time())}_{uuid.uuid4().hex[:6]}_{name}"
            size = 0
            too_big = False
            with open(dest, "wb") as f:
                while chunk := await part.read_chunk(1 << 20):
                    size += len(chunk)
                    if size > 500 * 1024 * 1024:
                        too_big = True
                        break
                    await loop.run_in_executor(None, f.write, chunk)
            if too_big:
                try:
                    dest.unlink()
                except OSError:
                    pass
                return web.json_response({"ok": False, "error": "file too large (500 MB max)"}, status=413)
            paths.append(str(dest))
        return web.json_response({"paths": paths})

    async def feedback(request: web.Request) -> web.Response:
        """A note from the dashboard, saved on this Mac (feedback.jsonl). Nothing is sent anywhere."""
        if not _local_only(request):
            return web.json_response({"ok": False, "error": "bad origin"}, status=403)
        try:
            d = await request.json()
            text = " ".join(str(d.get("text", "")).split())[:2000]
        except Exception:
            return web.json_response({"ok": False}, status=400)
        if not text:
            return web.json_response({"ok": False, "error": "empty"}, status=400)
        path = config.DATA_DIR / "feedback.jsonl"
        with open(path, "a", encoding="utf-8") as f:
            f.write(json.dumps({"t": time.time(), "text": text}, ensure_ascii=False) + "\n")
        return web.json_response({"ok": True})

    async def memory_graph(request: web.Request) -> web.Response:
        """The memory as a graph, for the dashboard's Memory tab. Polled while the tab is open."""
        from jarvis import memory
        try:
            return web.json_response(memory.graph())
        except Exception as e:  # noqa: BLE001
            return web.json_response({"nodes": [], "links": [], "count": 0, "error": str(e)[:120]})

    async def diagnostics(request: web.Request) -> web.Response:
        """What is working right now, for the dashboard's diagnostics panel (D). Nothing private."""
        import json as _j

        def _count_errors() -> int:
            n = 0
            try:
                cutoff = time.time() - 3600
                with open(config.ACTION_LOG, "rb") as f:        # only the tail: ~400 lines
                    f.seek(0, 2)
                    f.seek(max(0, f.tell() - 400 * 600))
                    lines = f.read().decode("utf-8", "ignore").splitlines()[-400:]
                for line in lines:
                    try:
                        d = _j.loads(line)
                    except ValueError:
                        continue                                # a cut first line
                    if d.get("outcome") == "error" and d.get("ts", 0) > cutoff:
                        n += 1
            except Exception:
                pass
            return n

        recent_errors = await asyncio.get_running_loop().run_in_executor(None, _count_errors)
        from jarvis import __version__
        return web.json_response({
            "version": __version__,
            "usage": _usage(),
            "stats": st.last_stats,
            "light": light.on(),
            "light_mode": light.mode(),
            "listening": not hub.listening_paused,
            "mic_asleep": bool(getattr(hub, "mic_sleeping", False)),
            "state": hub.state,
            "provider": hub.provider,
            "errors_last_hour": recent_errors,
            "speed": __import__("jarvis.timing", fromlist=["summary"]).summary(),
            "online": __import__("jarvis.netwatch", fromlist=["online"]).online,
            "cloud_ears": __import__("jarvis.voice.geminiears", fromlist=["used"]).used,
            "focus": __import__("jarvis.autopilot", fromlist=["focusing"]).focusing(),
            "quiet_now": __import__("jarvis.autopilot", fromlist=["quiet_now"]).quiet_now(),
            "tools": len(__import__("jarvis.tools.registry", fromlist=["REGISTRY"]).REGISTRY),
            "always_ask": sorted(__import__("jarvis.tools.registry", fromlist=["ALWAYS_ASK"]).ALWAYS_ASK),
            "shortcuts": {"Space": "talk without the wake word", "Esc": "stand down (stop)",
                          "D": "this panel", "S": "settings", "H": "what to say", "F": "feedback", "M": "mic on or off"},
        })

    async def voices_list(request: web.Request) -> web.Response:
        from jarvis import voices
        return web.json_response({"voices": voices.listing()})

    async def voice_pick(request: web.Request) -> web.Response:
        from jarvis import voices
        if not _origin_ok(request):
            return web.json_response({"ok": False, "error": "not from here"}, status=403)
        try:
            body = await request.json()
        except Exception:
            body = {}
        v = voices.pick(str(body.get("name", "")))
        if v is None:
            return web.json_response({"ok": False, "error": "no such voice"}, status=400)
        return web.json_response({"ok": True, "voice": v})

    def _local_only(request: web.Request) -> bool:
        """Settings change keys, so a page on another site must not be able to call them. The Origin is checked
        against this Mac's own fixed names, never against the request's Host, which the caller chooses."""
        return _origin_ok(request)

    async def settings_get(request: web.Request) -> web.Response:
        from jarvis import keystore, voices
        from jarvis import emailaccounts
        from jarvis import theme, settings
        return web.json_response({**keystore.status(), "voices": voices.listing(), "mail": emailaccounts.listing(),
                                  "accent": theme.current(), "presets": theme.PRESETS,
                                  "cloud_ears": settings.get("cloud_ears", "on") != "off",
                                  "quiet": settings.get("quiet", "") or "23-7",
                                  "conversation": settings.get("conversation", "on") != "off",
                                  "indic_voice": "quick" if settings.get("indic_voice", "natural") == "quick" else "natural",
                                  "light": light.mode(), "light_on": light.on()})

    async def settings_post(request: web.Request) -> web.Response:
        from jarvis import keystore, settings
        if not _local_only(request):
            return web.json_response({"ok": False, "error": "not from here"}, status=403)
        try:
            b = await request.json()
        except Exception:
            b = {}
        what = b.get("what")
        if what == "key" and keystore.set_key(str(b.get("provider", "")), str(b.get("value", ""))):
            pass
        elif what == "order":
            keystore.set_chain([str(x) for x in (b.get("order") or [])])
        elif what == "ollama":
            keystore.set_ollama(str(b.get("url", "")))
        elif what == "cloud_ears":
            settings.put("cloud_ears", "on" if b.get("value") else "off")
        elif what == "indic_voice":
            v = str(b.get("value", "")).strip().lower()
            if v not in ("quick", "natural"):
                return web.json_response({"ok": False, "error": "quick or natural"}, status=400)
            settings.put("indic_voice", v)
        elif what == "conversation":
            settings.put("conversation", "on" if b.get("value") else "off")
        elif what == "light":
            v = str(b.get("value", "")).strip().lower()
            if v not in light.MODES:
                return web.json_response({"ok": False, "error": "auto, on or off"}, status=400)
            settings.put("light", v)
            hub.emit("light", on=light.on())
        elif what == "quiet":
            v = str(b.get("value", "")).strip().lower()
            m = __import__("re").fullmatch(r"(\d{1,2})-(\d{1,2})", v)
            # the same rule as autopilot.quiet_window: hours 0-23, and two different ones
            if v != "off" and not (m and int(m[1]) <= 23 and int(m[2]) <= 23 and int(m[1]) != int(m[2])):
                return web.json_response({"ok": False, "error": "bad hours"}, status=400)
            settings.put("quiet", v)
        elif what == "accent":
            from jarvis import theme
            if theme.set_accent(str(b.get("value", ""))) is None:
                return web.json_response({"ok": False, "error": "not a colour"}, status=400)
        else:
            return web.json_response({"ok": False, "error": "bad request"}, status=400)
        return web.json_response({"ok": True, **keystore.status()})

    async def mail_account(request: web.Request) -> web.Response:
        """Add or remove an email account (app password). Adding tests the login first."""
        from jarvis import emailaccounts
        if not _local_only(request):
            return web.json_response({"ok": False, "error": "not from here"}, status=403)
        try:
            b = await request.json()
        except Exception:
            b = {}
        if b.get("remove"):
            emailaccounts.remove(str(b.get("email", "")))
            return web.json_response({"ok": True, "mail": emailaccounts.listing()})
        why = await asyncio.get_running_loop().run_in_executor(
            None, emailaccounts.add, str(b.get("email", "")), str(b.get("password", "")), str(b.get("host", "")))
        if why:
            return web.json_response({"ok": False, "error": why}, status=400)
        return web.json_response({"ok": True, "mail": emailaccounts.listing()})

    app.router.add_post("/api/mail-account", mail_account)
    app.router.add_get("/api/settings", settings_get)
    app.router.add_post("/api/settings", settings_post)
    app.router.add_get("/api/voices", voices_list)
    app.router.add_post("/api/voice", voice_pick)
    app.router.add_get("/api/diagnostics", diagnostics)
    app.router.add_get("/api/memory-graph", memory_graph)
    app.router.add_post("/api/feedback", feedback)
    app.router.add_post("/api/upload", upload)
    app.router.add_get("/ws", ws_handler)
    app.router.add_get("/{name:.+}", static)
    return app


def _usage() -> dict:
    try:
        from jarvis import usage
        return usage.summary()
    except Exception:  # noqa: BLE001 - the panel shows the rest
        return {}


def _status() -> dict:
    from jarvis import status
    return status.summary()


def _list_prepared() -> list:
    from jarvis import prepared
    return prepared.open_items()


def _list_jobs() -> list:
    from jarvis import jobs
    return [jobs.public(j) for j in jobs.list_jobs()[-30:]]


def _handle(d: dict) -> None:
    t = d.get("type")
    if t == "job_start":
        from jarvis import agents
        goal = str(d.get("goal", "")).strip()
        if goal:
            try:
                agents.start(goal)
            except RuntimeError as e:
                hub.activity(str(e), "warn")
                hub.emit("job_note", text=str(e))
        return
    if t == "job_again":
        from jarvis import agents
        try:
            agents.restart(str(d.get("job", "")))
        except RuntimeError as e:
            hub.emit("job_note", text=str(e))
        return
    if t == "job_save":
        keep(asyncio.ensure_future(_save_job(str(d.get("job", "")), str(d.get("to", "note")))))
        return
    if t == "job_answer":
        from jarvis import jobs
        jobs.answer_approval(str(d.get("job", "")), str(d.get("approval", "")), bool(d.get("allow")))
        return
    if t == "prepared_answer":
        from jarvis import prepared
        item = str(d.get("id", ""))
        if d.get("allow"):
            keep(asyncio.ensure_future(_approve_draft(item)))   # held until it ends: a dropped task could stop mid-send
        else:
            prepared.dismiss(item)
        return
    if t == "suggestion_answer":
        keep(asyncio.ensure_future(_answer_suggestion(str(d.get("id", "")), str(d.get("answer", "")))))
        return
    if t in ("proactive", "proactive_unmute"):
        from jarvis import suggestions
        if t == "proactive":
            suggestions.set_on(bool(d.get("on")))
        else:
            suggestions.unmute(str(d.get("kind", "")))
        return
    if t == "job_stop":
        from jarvis import agents
        agents.stop(str(d.get("job", "")))
        return
    if t == "command":
        text = str(d.get("text", "")).strip()
        files = [str(p) for p in (d.get("attachments") or []) if os.path.exists(os.path.expanduser(str(p)))][:20]
        if files:
            text = (text or "Take a look at what I attached.") + "\n[Attached: " + ", ".join(files) + "]"
        hub.submit(text, "typed")
    elif t == "pick":
        keep(asyncio.ensure_future(_pick(str(d.get("kind", "files")))))
    elif t == "stop":
        hub.interrupt()
    elif t == "permission":
        hub.resolve_permission(str(d.get("id")), bool(d.get("allow")))
    elif t == "capability":
        hub.set_capability(str(d.get("group")), bool(d.get("on")))
    elif t == "provider":
        keep(asyncio.ensure_future(_switch_provider(str(d.get("mode")))))
    elif t == "ears":
        hub.say("jarvis", hub.set_ears(str(d.get("mode"))))
    elif t == "listening":
        hub.set_listening_paused(bool(d.get("paused")))
    elif t == "ptt":
        hub.emit("ptt", down=bool(d.get("down")))
    elif t == "task_add":
        title = str(d.get("title", "")).strip()
        if title:
            _tasks_mod().add_task(title, d.get("due") or None)
    elif t == "task_done":
        _tasks_mod().set_done(d.get("id"), bool(d.get("done", True)))
    elif t == "task_delete":
        _tasks_mod().delete_task(d.get("id"))


async def _save_job(job_id: str, to: str) -> None:
    from jarvis import jobtalk
    _, line = await jobtalk.save(job_id, to)
    hub.emit("job_note", text=line)


async def _approve_draft(item_id: str) -> None:
    """The dashboard's Send on a drafted reply: send it and say how it went (approve() itself says nothing)."""
    from jarvis import prepared
    hub.say("jarvis", await prepared.approve(item_id))


async def _answer_suggestion(item_id: str, answer: str) -> None:
    """A click on a suggestion. Only a yes has something to tell; the card itself shows the rest."""
    from jarvis import suggestions
    line = await suggestions.answer(item_id, answer)
    if answer == "yes":
        hub.say("jarvis", line)


_switch_clicks = 0


async def _switch_provider(mode: str) -> None:
    """The dashboard's Local/Cloud switch. Checking (and maybe starting) Ollama blocks for seconds, so it runs off
    the event loop and its answer is handed to the switch. His last click wins: a switch still checking Ollama
    when he clicks again is dropped."""
    global _switch_clicks
    _switch_clicks += 1
    mine, switches = _switch_clicks, getattr(hub, "provider_switches", 0)
    ready = None
    if mode == "local" and hub.provider != "local":
        from .ollama_brain import ollama_ready
        ready = await asyncio.to_thread(ollama_ready, True)
        if mine != _switch_clicks or getattr(hub, "provider_switches", 0) != switches:
            return                       # he clicked again, or switched by voice meanwhile: the later choice wins
    hub.say("jarvis", hub.set_provider(mode, ready=ready))


async def _pick(kind: str) -> None:
    """Open the Mac's own file or folder chooser and send what was chosen back to the dashboard.
    This gives real paths, so folders and huge videos need no upload."""
    what = ('choose folder with prompt "Attach a folder to Jarvis" with multiple selections allowed'
            if kind == "folder" else
            'choose file with prompt "Attach files to Jarvis" with multiple selections allowed')
    script = f'''
tell application "System Events" to activate
tell application "System Events"
    set picked to {what}
end tell
set out to ""
repeat with p in picked
    set out to out & (POSIX path of p) & linefeed
end repeat
return out'''
    proc = await asyncio.create_subprocess_exec("osascript", "-e", script, stdout=asyncio.subprocess.PIPE,
                                                stderr=asyncio.subprocess.DEVNULL)
    out, _ = await proc.communicate()
    paths = [p for p in out.decode().splitlines() if p.strip()]
    if paths:
        hub.emit("picked", paths=paths)


async def start_server() -> web.AppRunner:
    if hub.loop is None:
        hub.bind_loop(asyncio.get_running_loop())
    runner = web.AppRunner(_make_app())
    await runner.setup()
    await web.TCPSite(runner, config.HOST, config.PORT).start()
    return runner


async def stop_server(runner: web.AppRunner) -> None:
    await runner.cleanup()
