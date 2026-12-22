"""Fixes to the background services and their tools (review ids are in each section's heading)."""
import asyncio
import datetime as dt
import json
import os
import time
from types import SimpleNamespace

import pytest

from jarvis import actionlog, autopilot, claudewatch, config, habits, learned, reminders, routines, standing, tasks
from jarvis.core import Hub, hub
from jarvis.tools import agent, android, exams, files, media_control, night, web
from jarvis.tools.registry import REGISTRY, ToolError


def run(c):
    return asyncio.run(c)


@pytest.fixture
def home(tmp_path, monkeypatch):
    h = tmp_path / "home"
    h.mkdir()
    old = files.HOME
    monkeypatch.setattr(files, "HOME", h)
    monkeypatch.setattr(files, "SECRET_DIRS", [h / d.relative_to(old) for d in files.SECRET_DIRS])
    monkeypatch.setattr(files, "PROTECTED", {str(h), str(h / "Desktop"), str(h / "Documents")})
    return h


@pytest.fixture
def no_sleep(monkeypatch):
    async def nap(_s):
        return None
    monkeypatch.setattr(asyncio, "sleep", nap)


# ---------------------------------------------------------------- JSEC-3: names as the Mac's disk compares them
@pytest.mark.parametrize("path", ["~/.SSH/config", "~/.config/GH/hosts.yml", "~/.AWS/config", "~/library/keychains/x",
                                  "~/.\u017fsh/config", "~/.s\u200csh/config", "~/x/.ENV"])
def test_secrets_are_refused_however_they_are_spelled(path):
    with pytest.raises(ToolError, match="secrets"):
        files._p(path)


@pytest.mark.parametrize("path", ["~/library/LaunchAgents/x.plist", "~/LIBRARY/x", "~/Library/mobile documents/.x/a"])
def test_library_is_library_in_any_case_for_new_files(path):
    with pytest.raises(ToolError):
        files._p(path, write=True)


def test_synced_drives_still_work_in_any_case(home):
    assert files._p(str(home / "library" / "mobile documents" / "a.txt"), write=True)
    assert files._p(str(home / "Library" / "CloudStorage" / "GoogleDrive-x" / "a.txt"), write=True)
    assert files._view_path(str(home / "library" / "cloudstorage" / "D" / "a.png"))
    with pytest.raises(ToolError, match="hidden or Library"):
        files._view_path(str(home / "library" / "Cookies" / "a.png"))
    with pytest.raises(ToolError, match="hidden or Library"):
        files._view_path("/Volumes/Backup/Users/x/library/a.png")


def test_protected_folders_in_any_case_and_accent_form(home, monkeypatch):
    monkeypatch.setattr(files, "PROTECTED", {str(home / "Desktop"), str(home / "Caf\u00e9")})
    assert files._is_protected(home / "desktop") and files._is_protected(home / "Cafe\u0301")
    assert not files._is_protected(home / "Desktop" / "a")


# ---------------------------------------------------------------- T10, T24, T25: files
def test_trashing_an_alias_takes_the_alias_not_the_original(home, monkeypatch):
    (home / "Projects").mkdir()
    (home / "Desktop").mkdir()
    link = home / "Desktop" / "link"
    link.symlink_to(home / "Projects")
    sent = []

    async def osa(script, timeout=0):
        sent.append(script)
        return 0, ""
    monkeypatch.setattr(files.registry, "osa", osa)
    run(files.move_to_trash(str(link)))
    assert str(link) in sent[0] and "Projects" not in sent[0]
    (home / ".ssh").mkdir()
    (home / ".ssh" / "l").symlink_to(home / "Projects")
    with pytest.raises(ToolError, match="secrets"):              # the alias's own place is checked too
        run(files.move_to_trash(str(home / ".ssh" / "l")))


def test_moving_to_a_folder_that_is_not_there_yet_makes_it(home):
    (home / "report.pdf").write_text("x")
    run(files.move_or_rename(str(home / "report.pdf"), str(home / "Archive") + "/"))
    assert (home / "Archive" / "report.pdf").read_text() == "x"


def test_a_name_that_differs_only_in_capitals_can_be_changed(home, monkeypatch):
    """On the Mac's disk foo.txt "exists" once Foo.txt does; it is the same file (a hard link stands in for that)."""
    (home / "Foo.txt").write_text("x")
    if not (home / "foo.txt").exists():
        os.link(home / "Foo.txt", home / "foo.txt")
    moved = []
    monkeypatch.setattr(files.shutil, "move", lambda a, b: moved.append((a, b)))
    run(files.move_or_rename(str(home / "Foo.txt"), str(home / "foo.txt")))
    assert moved


def test_another_file_is_never_overwritten(home):
    (home / "a.txt").write_text("1")
    (home / "b.txt").write_text("2")
    with pytest.raises(ToolError, match="already exists"):
        run(files.move_or_rename(str(home / "a.txt"), str(home / "b.txt")))


def test_mdfind_log_lines_are_not_results(monkeypatch):
    async def sh(args, timeout=0):
        return 0, "2026-12-19 10:00:00.1 mdfind[1:2] [UserQueryParser] Loading keywords"
    monkeypatch.setattr(files.registry, "sh", sh)
    assert run(files.find_files("nothing")) == "No files found."


# ---------------------------------------------------------------- JSEC-8, T5, T18: the phone
@pytest.mark.parametrize("label", ["Place your order", "Delete", "Confirm", "Transfer", "Purchase", "Order", "Order now",
                                   "Remove", "Uninstall", "Subscribe", "Swipe to pay", "Move to bin", "Place order"])
def test_taps_that_pay_or_delete_ask(label):
    assert REGISTRY["phone_tap"].must_ask({"text": label})


@pytest.mark.parametrize("label", ["Orders", "Back", "Order history", "Track order", "Biryani", "Order details",
                                   "Subscriptions", "Confirmed", "Deleted items", "Next"])
def test_everyday_taps_do_not_ask(label):
    assert not REGISTRY["phone_tap"].must_ask({"text": label})


def test_enter_with_a_space_still_asks():
    assert REGISTRY["phone_key"].must_ask({"key": " enter "})


def _adb(monkeypatch, answers):
    calls = []

    async def adb(*args, timeout=15.0):
        calls.append(args)
        if args == ("devices",):
            return "List of devices attached\nABC\tdevice\n"
        for word, out in answers.items():
            if word in args:
                return out
        return ""
    monkeypatch.setattr(android, "_adb", adb)
    return calls


def test_a_failed_screen_read_never_uses_the_last_screen(monkeypatch):
    calls = _adb(monkeypatch, {"dump": "ERROR: could not get idle state.",
                               "cat": '<?xml version="1.0"?><hierarchy><node text="Next" bounds="[0,0][2,2]"/></hierarchy>'})
    with pytest.raises(ToolError, match="moving"):
        run(android.phone_tap("Next"))
    assert not any("tap" in c for c in calls)
    words = [next((w for w in ("rm", "dump") if w in c), "") for c in calls]
    assert words.index("rm") < words.index("dump")


MUSIC, TUBE = "com.google.android.apps.youtube.music", "com.google.android.youtube"


def test_the_app_he_named_is_opened(monkeypatch):
    calls = _adb(monkeypatch, {"query-activities": f"2 activities found:\n  {MUSIC}/.A\n  {TUBE}/.B\n",
                               "packages": f"package:{MUSIC}\npackage:{TUBE}\n"})
    assert run(android.phone_open_app("YouTube")) == "Opened YouTube on the phone."
    assert TUBE in calls[-1]


def test_app_matching():
    assert android.pick_app("YouTube Music", [TUBE, MUSIC]) == (MUSIC, True)
    assert android.pick_app("Instagram", ["com.instagram.android"]) == ("com.instagram.android", True)
    assert android.pick_app("YouTube", [MUSIC]) == (MUSIC, False)              # the reply names what was opened
    assert android.pick_app("WhatsApp", ["com.whatsapp.w4b", "com.whatsapp"]) == ("com.whatsapp", True)
    with pytest.raises(ToolError, match="not sure"):
        android.pick_app("foo", ["com.a.foobar", "com.b.foobaz"])
    with pytest.raises(ToolError, match="cannot find"):
        android.pick_app("Zoom", [TUBE])


def test_an_older_phone_without_the_launcher_query(monkeypatch):
    calls = _adb(monkeypatch, {"query-activities": "Error: unknown command", "packages": f"package:{TUBE}\n"})
    run(android.phone_open_app("youtube"))
    assert TUBE in calls[-1]


# ---------------------------------------------------------------- JSEC-13, T19, T31: the web
@pytest.mark.parametrize("host", ["\uff11\uff12\uff17.0.0.1", "127\u30020\u30020\u30021", "\u2460\u2461\u2466.0.0.1",
                                  "localhost\u3002", "127.0.0.1.", "\u24dbocalhost"])
def test_local_addresses_in_other_digits_are_refused(host):
    with pytest.raises(ToolError):
        web._check_public_url(f"http://{host}/")


def test_public_names_still_pass():
    for u in ("https://example.com/a", "https://b\u00fccher.de/", "http://8.8.8.8/"):
        assert web._check_public_url(u) == u


@pytest.mark.parametrize("facts,city", [
    (["His friend Ravi is from Delhi."], ""),
    (["His sister lives in Delhi."], ""),
    (["His sister lives in Delhi.", "He lives in Pune."], "Pune"),
    (["He lives in Hyderabad with his family."], "Hyderabad"),
    (["He is from Delhi.", "He lives in Navi Mumbai."], "Navi Mumbai"),
    (["He currently lives in New Delhi, India."], "New Delhi"),
    (["He is from Pune."], "Pune"),
    (["His city is Rio de Janeiro."], "Rio de Janeiro"),
    (["Sam lives in Pune."], "Pune"),
])
def test_the_weather_is_for_his_city_not_a_relatives(monkeypatch, facts, city):
    from jarvis import memory
    monkeypatch.setattr(config, "HOME_CITY", "")
    monkeypatch.setattr(config, "USER_NAME", "Sam")
    monkeypatch.setattr(memory, "facts", lambda: facts)
    assert web.home_city() == city


def test_a_page_inside_one_form_is_read_and_a_pdf_is_not(monkeypatch):
    from aiohttp import web as aw
    from aiohttp.test_utils import TestServer
    monkeypatch.setattr(web, "_check_public_url", lambda u: u)
    bodies = {"/form": (b"<html><body><form>" + b"<p>Timetable for Monday morning.</p>" * 5 + b"</form></body></html>", "text/html"),
              "/pdf": (b"%PDF-1.7 \x00\x01" + b"x " * 80, "application/pdf"), "/sly": (b"%PDF-1.7 \x00\x01" + b"x " * 80, "text/html")}

    async def page(req):
        body, kind = bodies[req.path]
        return aw.Response(body=body, content_type=kind)

    async def go():
        app = aw.Application()
        app.router.add_get("/{x}", page)
        async with TestServer(app) as s:
            assert "Timetable for Monday" in await web.read_webpage(str(s.make_url("/form")))
            for p in ("/pdf", "/sly"):
                with pytest.raises(ToolError, match="PDF"):
                    await web.read_webpage(str(s.make_url(p)))
    run(go())


# ---------------------------------------------------------------- SV-1/T16, SV-6: repeating reminders
@pytest.mark.parametrize("said,rule", [
    ("day", "day"), ("every day", "day"), ("daily", "day"), ("every morning", "day"), ("week", "week"),
    ("every week", "week"), ("monday", "mon"), ("every Mondays", "mon"), ("weekdays", "mon,tue,wed,thu,fri"),
    ("week days", "mon,tue,wed,thu,fri"), ("weekend", "sat,sun"), ("fri, mon and wed", "mon,wed,fri"),
    ("monday to friday", "mon,tue,wed,thu,fri"), ("Sat-Mon", "mon,sat,sun"), ("weekly on tuesday", "tue"),
    ("tues & thurs", "tue,thu"), ("weekdays and saturday", "mon,tue,wed,thu,fri,sat"), ("weekdays, weekends", "day"),
])
def test_how_often_is_understood(said, rule):
    assert reminders.repeat_rule(said) == rule


@pytest.mark.parametrize("said", ["month", "every other day", "two weeks", "every day except sunday", "monday to", "fortnight"])
def test_an_interval_it_cannot_keep_is_refused_not_guessed(said, tmp_path, monkeypatch):
    monkeypatch.setattr(reminders, "FILE", tmp_path / "r.json")
    with pytest.raises(ToolError, match="every day, every week"):
        run(night.repeat_reminder("x", "09:00", said))
    assert reminders._load() == []


def test_every_monday_comes_on_mondays(tmp_path, monkeypatch):
    monkeypatch.setattr(reminders, "FILE", tmp_path / "r.json")
    out = run(night.repeat_reminder("Lab", "09:00", "monday"))
    x = reminders._load()[0]
    at = dt.datetime.fromtimestamp(x["at"])
    assert "every Monday at 09:00" in out and at.weekday() == 0 and at > dt.datetime.now() and at.hour == 9
    nxt = dt.datetime.fromtimestamp(reminders.next_time(x["at"], x["repeat"], now=x["at"]))
    assert (nxt.date() - at.date()).days == 7
    run(night.repeat_reminder("Gym", "07:00", ["sat", "sun"]))                # a model may send a list
    assert reminders._load()[1]["repeat"] == "sat,sun"


def test_weekday_reminders_skip_the_weekend_and_old_ones_still_work():
    fri = dt.datetime(2026, 12, 18, 9, 0).timestamp()
    assert dt.datetime.fromtimestamp(reminders.next_time(fri, "mon,tue,wed,thu,fri", now=fri)) == dt.datetime(2026, 12, 21, 9)
    assert dt.datetime.fromtimestamp(reminders.next_time(fri, "day", now=fri)) == dt.datetime(2026, 12, 19, 9)
    assert dt.datetime.fromtimestamp(reminders.next_time(fri, "week", now=fri)) == dt.datetime(2026, 12, 25, 9)


@pytest.mark.skipif(not hasattr(time, "tzset"), reason="needs tzset")
def test_a_daily_reminder_keeps_its_time_when_the_clocks_change(monkeypatch):
    monkeypatch.setenv("TZ", "America/New_York")
    time.tzset()
    try:
        at = dt.datetime(2026, 3, 7, 7, 30).timestamp()
        for rule in ("day", "week"):
            assert dt.datetime.fromtimestamp(reminders.next_time(at, rule, now=at)).hour == 7
    finally:
        monkeypatch.undo()
        time.tzset()


# ---------------------------------------------------------------- SV-5, JV-01: saying things at the right moment
def test_snooze_during_the_notifications_means_the_one_just_said(tmp_path, monkeypatch):
    monkeypatch.setattr(reminders, "FILE", tmp_path / "r.json")
    old = reminders.add("old one", dt.datetime.now() - dt.timedelta(hours=1))
    reminders.mark_done([old["id"]])
    reminders.add("call mom", dt.datetime.now() - dt.timedelta(seconds=1))
    seen = []

    async def notify(line):
        seen.append(reminders.last_spoken()["title"])
        return True
    monkeypatch.setattr(reminders, "notify_mac", notify)
    assert run(reminders.fire_due(Hub())) == 1
    assert seen == ["call mom"]


def test_a_listening_mic_does_not_hold_news_back_but_his_voice_does():
    h = Hub()
    h.state = "listening"
    assert autopilot.may_speak(h)
    h.user_speaking = True
    assert not autopilot.may_speak(h)
    h.user_speaking, h.state = False, "speaking"
    assert not autopilot.may_speak(h)
    h.state = "idle"
    h._pending["q"] = None
    assert not autopilot.may_speak(h)


def test_reminders_and_mail_are_said_while_the_mic_listens(tmp_path, monkeypatch):
    from jarvis import mailwatch
    monkeypatch.setattr(reminders, "FILE", tmp_path / "r.json")
    monkeypatch.setattr(mailwatch, "SEEN", tmp_path / "s.json")
    mailwatch._save([])

    async def notify(line):
        return True
    monkeypatch.setattr(reminders, "notify_mac", notify)
    reminders.add("x", dt.datetime.now() - dt.timedelta(seconds=1))
    h = Hub()
    h.state = "listening"
    h.user_speaking = True
    row = {"id": "<1@x>", "score": 2, "sender": "Dean", "subject": "Fee", "uni": True}
    assert run(reminders.fire_due(h)) == 0 and run(mailwatch.check(h, [row])) == []
    h.user_speaking = False
    assert run(reminders.fire_due(h)) == 1 and len(run(mailwatch.check(h, [row]))) == 1


# ---------------------------------------------------------------- SV-4: watching Claude Code
def test_a_later_turn_is_watched_to_its_end(monkeypatch):
    clock = {"t": 1_000_000.0}

    def minute():
        return (clock["t"] - 1_000_000.0) / 60

    def session(title):
        return None, {"completedTurns": 2 if minute() >= 75 else 1 if minute() >= 5 else 0}

    def new(path, offset):
        step = {"type": "assistant", "message": {"content": [{"type": "tool_use", "name": "Bash", "input": {}}]}}
        return ([step] if 10 <= minute() < 75 else []), offset

    async def nap(s):
        clock["t"] += 60
    monkeypatch.setattr(claudewatch, "time", SimpleNamespace(time=lambda: clock["t"]))
    monkeypatch.setattr(claudewatch, "find_session", session)
    monkeypatch.setattr(claudewatch, "log_path", lambda meta: "log")
    monkeypatch.setattr(claudewatch, "read_new", new)
    monkeypatch.setattr(asyncio, "sleep", nap)
    h = Hub()
    said = []
    h.say = lambda who, text: said.append(text)
    w = claudewatch.Watch("x")
    w.turns0, w.path = 0, "log"
    run(w.run(h))
    assert len(said) == 2 and w.state == "stopped" and minute() < 75 + 63


# ---------------------------------------------------------------- SV-7, SV-9: what is kept
def test_a_new_routine_is_kept_when_the_box_is_full(tmp_path, monkeypatch):
    monkeypatch.setattr(learned, "FILE", tmp_path / "l.json")
    monkeypatch.setattr(learned, "safe_to_learn", lambda *a: True)
    learned._save({f"routine {i}": {"steps": [["x", {}]], "used": 1} for i in range(learned.MAX)})
    assert learned.learn("open my notes", [("open_app", {"name": "Notes"}, True)])
    assert learned.lookup("open my notes") and len(learned._load()) == learned.MAX


@pytest.mark.parametrize("mod,attr,add", [
    (reminders, "FILE", lambda: reminders.add("new", dt.datetime.now())),
    (standing, "FILE", lambda: standing.add("new", 2)),
    (config, "TASKS_FILE", lambda: tasks.add_task("new")),
])
def test_a_damaged_file_is_kept_aside_and_he_is_told(tmp_path, monkeypatch, mod, attr, add):
    f = tmp_path / "things.json"
    monkeypatch.setattr(mod, attr, f)
    told = []
    monkeypatch.setattr(hub, "activity", lambda text, *a, **k: told.append(text))
    monkeypatch.setattr(hub, "say", lambda *a, **k: None)
    monkeypatch.setattr(hub, "loop", None)
    for damaged, aside in ((b'[{"id": "1", "title": "old"},]', "things.json.bad"), (b"\xff[", "things.json.bad2")):
        f.write_bytes(damaged)
        add()
        assert (tmp_path / aside).read_bytes() == damaged
    assert len(json.loads(f.read_text())) == 1
    assert len([t for t in told if "damaged" in t]) == 2


def test_a_missing_or_empty_file_is_simply_empty(tmp_path):
    from jarvis import store
    assert store.load_json(tmp_path / "no.json", list) == []
    (tmp_path / "e.json").write_text("")
    assert store.load_json(tmp_path / "e.json", dict) == {} and not (tmp_path / "e.json.bad").exists()


# ---------------------------------------------------------------- SV-11, SV-12, SV-13
def test_background_job_steps_are_not_his_habits(tmp_path, monkeypatch):
    from jarvis import jobs
    monkeypatch.setattr(config, "ACTION_LOG", tmp_path / "a.jsonl")
    now = time.time()
    token = jobs.set_current("job1")
    try:
        for _ in range(4):
            for tool in ("search_web", "read_webpage"):
                actionlog.log(tool, {}, 1, "ok")
    finally:
        jobs.reset_current(token)
    rows = [json.loads(x) for x in config.ACTION_LOG.read_text().splitlines()]
    for i, r in enumerate(rows):
        r["ts"] = now - 86400 * (i // 2)                         # once a day, four days running
    config.ACTION_LOG.write_text("".join(json.dumps(r) + "\n" for r in rows))
    assert routines.candidates(now) == [] and habits.last_used(now) == {} and habits.week_counts(now) == {}
    assert "job" not in actionlog.log("news", {}, 1, "ok") and "news" in habits.last_used()


def test_the_away_tip_says_something_away_mode_can_do():
    assert dict(habits.FEATURES)["set_away"] == "turn on away mode"


def test_few_topics_are_spread_in_order():
    t = [x.split(": ")[1] for x in exams.plan_titles("Maths", ["A", "B", "C"], 7)]
    assert t == ["A", "A", "B", "B", "C", "C", "past paper and weak spots"]


# ---------------------------------------------------------------- a helper that ran out of steps
@pytest.mark.parametrize("out_of_steps,start", [(True, "(unfinished"), (False, "Half of it")])
def test_a_report_cut_off_at_the_step_limit_is_marked_unfinished(monkeypatch, out_of_steps, start):
    class Helper:
        failed = False

        def __init__(self):
            self._parts, self.out_of_steps = [], out_of_steps

        async def _chat(self, job):
            self._parts.append("Half of it.")
    monkeypatch.setattr(hub, "spawn_agent", lambda note: Helper())
    out = run(agent._one(1, "job"))
    assert out.startswith(start) and "Half of it." in out


# ---------------------------------------------------------------- T4: stopping the sound
CHROME = '   pid 777(Google Chrome): [0x2] 00:00:03 NoIdleSleepAssertion named: "Playing audio"  \n'
OUTPUT = ('   pid 304(coreaudiod): [0x1] 00:06:35 PreventUserIdleSystemSleep named: "com.apple.audio.x"  \n'
          '\tCreated for PID: 900. \n\tResources: audio-out BuiltInSpeakerDevice \n')


@pytest.fixture
def mac(monkeypatch, no_sleep):
    """pmset's text is taken from `texts` one after the other (the last one stays)."""
    from jarvis.voice import media
    st = SimpleNamespace(texts=[], keys=0, scripts=[], states={}, owner="/applications/vlc.app/contents/macos/vlc")

    async def zsh(cmd, timeout=0):
        return 0, st.texts.pop(0) if len(st.texts) > 1 else st.texts[0]

    async def osa(script, timeout=0):
        st.scripts.append(script)
        for app in ("Music", "Spotify"):
            if f'"{app}" to player state' in script:
                return 0, st.states.get(app, "not running")
            if f'"{app}" to pause' in script:
                st.states[app] = "paused"
        return 0, "1"

    def press():
        st.keys += 1
    monkeypatch.setattr(media_control.registry, "zsh", zsh)
    monkeypatch.setattr(media_control.registry, "osa", osa)
    monkeypatch.setattr(media, "_is_own", lambda pid: False)
    monkeypatch.setattr(media, "_proc_name", lambda pid: st.owner)
    monkeypatch.setattr(media_control, "_press_play_pause", press)
    return st


def test_a_song_in_chrome_is_found_and_paused_not_restarted(mac):
    mac.texts = [CHROME, CHROME, CHROME, ""]                       # Chrome reports the end a little late
    assert run(media_control.stop_media()) == "Stopped the sound from Google Chrome."
    assert mac.keys == 0 and any("execute t javascript" in s for s in mac.scripts)


def test_spotify_is_paused_by_name(mac):
    mac.texts, mac.states, mac.owner = [OUTPUT], {"Spotify": "playing"}, "/applications/spotify.app/contents/macos/spotify"
    assert run(media_control.stop_media()) == "Stopped the sound from Spotify."
    assert mac.keys == 0


def test_another_app_gets_the_media_key_and_silence_is_checked(mac):
    mac.texts = [OUTPUT, OUTPUT, ""]
    assert run(media_control.stop_media()) == "Stopped the sound from vlc." and mac.keys == 1
    mac.texts = [OUTPUT]
    with pytest.raises(ToolError, match="vlc"):
        run(media_control.stop_media())
    mac.texts = [""]
    assert run(media_control.stop_media()) == "Nothing is playing right now."


def test_jarvis_s_own_voice_is_not_media(mac):
    mac.texts, mac.owner = [OUTPUT], "/usr/bin/say"
    assert run(media_control.playing_sources()) == []
