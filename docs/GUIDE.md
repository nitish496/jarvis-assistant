# Jarvis: the full guide

Everything about installing, using and changing Jarvis. For the short version, see the [README](../README.md).

## Requirements
- A Mac: Apple Silicon with macOS 14 or newer (developed on macOS 27), or Intel with macOS 13 or newer, where
  Jarvis runs in light mode (see [Heat and battery](#heat-and-battery)). Windows and Linux are not supported: Jarvis works through macOS apps.
- Python 3.12 and [uv](https://docs.astral.sh/uv/)
- An Anthropic API key (or a Gemini key; see `.env.example`)
- A microphone

## Install
```bash
git clone https://github.com/nitish496/jarvis-assistant.git
cd jarvis-assistant
scripts/install.sh          # makes .venv, installs packages, asks your first name and API key (Anthropic or Gemini), writes .env,
                            # and offers to download the voice (about 350 MB)
scripts/run.sh              # start Jarvis and open the dashboard
```
The installer needs [uv](https://docs.astral.sh/uv/) (`brew install uv`). It never overwrites an existing `.env`,
and if you stop it half-way it leaves no `.env` behind, so running it again asks again. Run it again at any time
after an update: it keeps your `.env` and only installs what changed. `scripts/get_voice.sh` downloads the voice
later if you skipped it (each file is checked against its known checksum). `scripts/run.sh --version` shows the
installed version; what changed between versions is in [CHANGELOG.md](../CHANGELOG.md).

Installing from a release instead of git: download `jarvis-<version>.tar.gz` from the releases page, check it with
`shasum -a 256 -c jarvis-<version>.tar.gz.sha256`, unpack it and run `scripts/install.sh` inside.
To do it by hand instead:
```bash
uv venv --python 3.12 .venv
uv pip install --python .venv/bin/python -r requirements.txt
cp .env.example .env        # then fill in ANTHROPIC_API_KEY=... and JARVIS_USER_NAME=YourName
```
The folder can live anywhere; nothing assumes `~/Jarvis`.

On an Intel Mac the speech model is another one, about 200 MB from GitHub, kept in `models/whisper/`.

First run downloads models (needs internet once, then works offline apart from Claude):
- openWakeWord models: a few MB, stored in `models/`.
- Whisper speech model (`mlx-community/whisper-small.en-mlx`): roughly 480 MB, stored in the Hugging Face cache (`~/.cache/huggingface`). The smaller `base.en` model misheard "Jarvis" on real microphone audio in testing, so `small.en` is the default. Change it with `JARVIS_WHISPER_MODEL` in `.env`.

## Setup check, costs and backups
- `scripts/doctor.sh` checks the setup and says what to fix (`--online` also tests the Anthropic key).
- "Jarvis, how much have I spent?" gives this month's and today's Claude cost (estimated from list prices; your
  Anthropic console has the exact bill). `JARVIS_MONTHLY_BUDGET=20` in `.env` warns at 80% and then switches to
  the smaller model until the month ends.
- "Jarvis, back up my data" (or `.venv/bin/python -m jarvis.backup`) saves what Jarvis knows about you to
  `~/Documents/Jarvis Backups`; keys are never in it. On a new Mac: install, then
  `.venv/bin/python -m jarvis.backup restore <file.zip>` with Jarvis quit. Restore replaces Jarvis's data with the backup's; what
  was there is first saved to a new backup.

## Permissions
macOS grants permissions to the **host app**, not to Python. When you run Jarvis from Terminal, the permissions
belong to Terminal; when you run the packaged `dist/Jarvis.app` they belong to Jarvis. `python -m jarvis.permcheck`
therefore reports the permissions of whichever app launched it.

| Permission | Why | Where (System Settings > Privacy & Security) |
|---|---|---|
| Microphone | hear you | Microphone |
| Accessibility | Option+Space hotkey, controlling apps | Accessibility (add the app under Input Monitoring too if the hotkey does nothing) |
| Automation: Music, Finder, System Events | play songs, handle files, volume | Automation, under the host app |
| Calendars | read your events, including repeating ones | Calendars (full access) |
| Screen Recording | only if you ask Jarvis to look at the screen | Screen & System Audio Recording |
| Full Disk Access | only for protected folders such as Mail | Full Disk Access |

Jarvis checks these at startup and lists any missing one in the dashboard activity feed (as a warning).
The menu bar item "Check Permissions…" re-checks and opens the right pane. Automation entries show
"unknown" until the target app is running, because Jarvis never launches Music just to test it.

## Running
- `scripts/run.sh` runs from the project folder and opens the dashboard. Flags: `--no-voice`, `--no-menubar`,
  `--no-brief`, `--open`, `--port N`.
- Menu bar icon: `◉ J` idle, `● J` listening, `◌ J` thinking, `♪ J` speaking, `? J` waiting for your OK, `⏸ J` paused.
  Menu: Open Dashboard, Pause/Resume Listening, Stop All, Check Permissions…, Quit.
- Dashboard: http://127.0.0.1:8765/ (native window via the menu, or any browser).
- Say "Jarvis, ..." or hold **Control+Space** (or Option+Space) to talk without the wake word. One hold takes up to
  30 seconds. If Jarvis is waiting for your OK, hold and say yes or no to answer it.
- Say "good morning" for the day's briefing. New mail that needs you (university mail, deadlines, fees, security
  alerts) is spoken as it arrives; set `JARVIS_UNI_DOMAINS` in `.env`, and `JARVIS_MAIL_WATCH=0` turns the alerts off.
  A university Google account that cannot be added to the Mail app is read through Safari, where you are signed
  in to it: set `JARVIS_UNI_MAIL` to its address. A tab opens on Gmail's unread feed, is read, and closes.
- Only one copy runs: starting a second just opens the dashboard.

### Voice
Jarvis speaks with Kokoro, a small speech model that runs on the Mac (files in `models/kokoro/`): one steady
voice, no internet, nothing sent out. `JARVIS_KOKORO_VOICE` picks the speaker (default `bm_george`; also
`bm_lewis`, `bm_daniel`, `bm_fable`). `JARVIS_TTS=charon` uses the Gemini live voice instead, `JARVIS_TTS=say`
the Mac voice.

### Heat and battery
Light mode does the same with less work: the dashboard draws fewer pictures a second and without blur, and its picture
stands still after 20 seconds in which nothing happens (it moves again as soon as Jarvis or you do something), the voice uses
two processor threads, and checks that nobody waits for run less often. No feature is switched off. It comes on by itself on an
Intel Mac, with four processor threads or fewer, with less than 8 GB of memory, and on any Mac for as long as macOS says it is
hot or in Low Power Mode. Settings (S) > Heat and battery fixes it to always or never; `JARVIS_LIGHT=on` in `.env` does the same.

Coolest setup for a small machine: the Mac voice (`JARVIS_TTS=say`), the cloud brain rather than a local model, and the
dashboard closed when you do not look at it (the voice, the menu bar and reminders keep working). On an Intel Mac the
trained local model does not run, and "interrupt by saying Jarvis" is checked every 1.2 s; talking over him still stops him at once.

### Launch at login
```bash
scripts/install_launch_agent.sh      # enable
scripts/uninstall_launch_agent.sh    # disable
```
This writes `~/Library/LaunchAgents/com.jarvis.assistant.plist` (restart only after a crash, not after Quit)
and loads it. If `dist/Jarvis.app` exists the agent uses it, so permissions attach to "Jarvis".

### Packaged app
`scripts/make_app.sh` builds `dist/Jarvis.app`, ad-hoc signed, no Dock icon. It is a **thin launcher around this
project folder**, not a self-contained redistributable: it runs the project's `.venv`, so the models, `.env`
and venv stay where they are and the build takes seconds. Moving the folder breaks it (rebuild). To share
Jarvis with other people, the next step is py2app or briefcase. Because the app is ad-hoc signed, macOS may
ask for each permission again after a rebuild.

### Learned tasks and feedback (from the NUS idea, made ours)

- **Remember a job:** after a multi-step job that works, Jarvis asks "remember this for next time?". If you say yes, it is saved as a recipe in the data folder (`~/Library/Application Support/Jarvis/recipes`), so an update never replaces it. The first three runs are said step by step; after that only the result.
- **Feedback:** the FEEDBACK button on the dashboard saves a note to `feedback.jsonl` on this Mac. Nothing is sent anywhere.

### Phone (Android)

- **Notifications:** in the Jarvis folder run `.venv/bin/python -m jarvis.phone setup`. It makes two long random topic names, saves them in `.env` and shows them. Install the free **ntfy** app on the Android phone, subscribe to both, and restart Jarvis. Keep them secret: anyone who knows the IN name can give Jarvis commands and answer his questions. Mail that needs you and reminders then also arrive on the phone. Jarvis can ask you a question on the phone; answer by publishing to the IN topic starting with the question code shown.
- **Calls:** not included. A real phone call needs a paid service (for example Twilio), so Jarvis notifies you instead.
- **Controlling the phone:** connect the phone with a cable, turn on Developer options and USB debugging, and tap Allow on the phone. Then Jarvis can read the screen, tap things by their text, type, open apps and press back/home. Sending a message is always asked first.
- **Old chats:** every conversation is saved on this Mac (one file a day, kept a year). Ask "what did I say about ..." to search them.

### Voice typing and the microphone

- **Typing mode:** say "Jarvis, start typing". Each phrase you say after that is typed into the app in front of you, after a short pause. Say "stop typing" to end it. Jarvis never types into its own window.
- **Faster:** a clear command is read by the quick model (about 0.1 s) instead of the large one (about 1 s). Unclear speech still goes to the large model.
- **MIC OFF really closes the microphone** (the orange dot goes out). Push-to-talk opens it again.

### Jarvis in the notch

`scripts/build_notch.sh` builds `notch/JarvisNotch.app`; Jarvis starts it on launch (`JARVIS_NOTCH=off` to skip). It hides inside the camera notch. Move the cursor onto the notch and it opens: the core animation on the left, the last few lines of chat on the right with one input row (type, mic to talk, arrow to send; allow or deny shows when Jarvis asks). The battery level (red when low, green with a bolt while charging) sits above the animation; the animation does not draw at all while the notch is closed and runs at a lower frame rate when idle, so the closed notch uses about 0.3% CPU. Stop, clipboard and dashboard are small icons that appear beside the animation on hover. Drop a file on it, or paste an image or a file (Cmd+V), and it is attached to your next message; hover a reply and press COPY; CLIPBOARD asks Jarvis about whatever you copied. It also opens by itself while Jarvis is speaking, and hides again after. Esc closes it.

### Memory

Jarvis keeps what it learns about you as structured notes (`memory.json`, version 2): each note has a kind (identity, preference, person, place, routine, project, other), when it was learned and last used. Only the notes that matter for what you just said come into each request, so it stays small as memory grows. Saying the same thing twice updates one note; a new "lives in ..." replaces the old one and keeps the old text as history. Notes nobody has needed for a year are let go; pinned notes stay ("pin that ..."). The old file is converted on first use, with a backup at `memory.json.v1.bak`.

### Settings (S), languages, offline
- **Settings (S):** accent colour, voice (Charon, Puck, Kore, Fenrir, Aoede, or Local), API keys (Gemini, OpenRouter, NVIDIA NIM, Groq, Cerebras, Claude), which server answers first, the Ollama address, and email accounts read with an app password (read only). Keys are saved in `.env` (mode 600) and only the last four characters are ever shown. Say "change your voice to Puck" or "make yourself violet" too.
- **Languages:** Whisper hears 99 languages; French, Spanish, Japanese and the like are read locally once detected. Telugu and other non-Latin speech is sent to Gemini as audio (not kept). Switch that off in Settings to keep all audio on the Mac. It is always off on the local model. On an Intel Mac a much smaller model does this: it needs Gemini to read Hindi properly, and it often misses the name before French or Spanish. Hold-to-talk needs no name.
- **Offline:** if the internet drops, Jarvis moves to the local model by himself, says so, and the notch shows NO NET. He returns to the cloud model when it is back (needs Ollama with a model).
- **Local model:** nothing is sent to Gemini. Jarvis does not look at your screen, photos, PDFs or recordings, does not read WhatsApp chats or answers in the Claude app, speaks with the Mac voice instead of the Gemini voice, and live mode does not start. Screen text is still read on the Mac for clicking and sending. A background job already running on a cloud model finishes there; Jarvis says so when you switch. Websites, mail and messages work as before: they go wherever you send them.

### Safety and the diagnostics panel (from the JARVIS repo, made ours)

- **Folder limits:** file tools only reach your home folder. SSH keys, cloud logins and the Keychain are refused. Reading any other file in a hidden or Library folder asks first, and nothing is moved out of those folders.
- **Always asks:** sending mail or messages (to the Claude desktop app too), deleting, moving to Trash and shell commands always ask first, whatever their normal level. This includes the keyboard and the mouse: typing or pressing Return in a terminal, Return in a chat, mail or the Claude app, and shortcuts, menu items and buttons that send, pay, delete or give permission. Jarvis does not learn to skip these. In code editors with a built-in terminal it asks before Return unless macOS says you are in the editor. The question shows the whole command or message.
- **Diagnostics (D):** state, mic, CPU, memory, battery, errors in the last hour, and the shortcuts. M toggles the mic, F sends feedback.

### Ordering food

Say "order my usual" or "order lunch". Jarvis opens your food app on the Android phone (see Phone above), builds the cart from what it has learned you like, and reads you the restaurant, items and total. It places the order only after you say yes. It never types card or bank details; the app's saved payment method is used. Any tap that pays or places an order asks you again on the Mac. Tell it your favourites once ("I like veg biryani from ...") and it remembers them.

### Personality and exams

- **Personality:** edit `persona.md` in the project folder to change how Jarvis talks. It is read on every request, so the same character comes back every time.
- **Exams:** say "my maths exam is on 19 November". Jarvis reminds you three days before (and offers a study summary) and on the morning of the exam, on the Mac and on your phone.

### Tabs

Every page Jarvis opens (search results, sites it types into, links you ask for) is remembered, and Jarvis closes those tabs after 20 minutes. Say "close the tabs" to close them at once. It never closes a tab it did not open.

### Talking without saying "Jarvis" every time, and Telugu

- **Conversation mode** (on by default): after Jarvis answers you by voice, you can keep talking for 25 seconds without his name. It starts a moment after he stops talking, ignores his own voice coming back through the mic and anything Whisper is unsure of, and ends when you say "thanks", "that's all" or "never mind". Say "conversation mode off" (or "on") to switch it. Music playing turns it off for that moment.
- **Telugu**: the default ears (EARS: EN+TE) pick English or Telugu for each thing you say. Whisper's own language guess cannot tell Telugu from Tamil or Hindi, so Jarvis reads clear English as English and tries anything else in both languages and keeps the more confident reading. "EARS: ALL" lets Whisper choose from every language. Telugu stop and yes/no words work ("ఆపు", "అవును", "వద్దు"). Telugu replies are written in everyday spoken Telugu and read by the cloud voice (Kokoro has no Telugu); without a Gemini key the Mac's Geeta voice reads them.
- **Pages with prices** (tickets, shops, bookings): `read_live_page` opens the link in Safari and reads what the page shows. For that, in Safari turn on Develop > **Allow JavaScript from Apple Events**; without it Jarvis reads the page off the screen instead, which is less reliable.

### Messages and away mode

- **Morning briefing** now also covers unread **WhatsApp** chats and **Instagram** DMs, after mail.
- **WhatsApp** is read from the desktop app's own chat file, read-only; nothing is clicked. macOS needs **Full Disk Access** for this: System Settings > Privacy & Security > Full Disk Access, add the app you start Jarvis from (Terminal, or Jarvis.app) and the Python it runs (`/opt/homebrew/Cellar/python@3.12/<version>/Frameworks/Python.framework/Versions/3.12/bin/python3.12`).
- **Instagram** is read from instagram.com in Safari, where you are signed in. Turn on Safari > Settings > Advanced > Show features for web developers, then Develop > **Allow JavaScript from Apple Events**. A tab opens, the inbox is read, the tab closes.
- **Replying**: "reply to Ravi on WhatsApp: I'll be there" or "reply to maya on Instagram ...". Every send asks first.
- **Away mode** ("Jarvis, I'm going out" / "I'm back"): while away, each new WhatsApp, Instagram and important mail message gets a reply drafted in your voice by the local model on this Mac, and **held**. Nothing is sent on its own. When you are back, Jarvis reads out what came in and the reply it would send; say "send the first one", "send two but say ...", or "drop three". Drafts never agree or refuse money, plans or favours for you; they say you will get back to them. Group chats are reported, not answered.

### Suggestions ("Jarvis noticed")

Every few minutes Jarvis looks at your calendar, tasks, reminders and open Mail, on your Mac and without a model, and
offers a few useful things: time for a deadline in a gap that is really free, a clash, the mail and files for your next
class, a reply you owe, a task that slipped. Each comes with its reason and one button; nothing happens until you say yes.
He says at most two a day aloud, never in quiet hours, in focus or while you are away.

- Answer with "yes", "later" (back in three hours), "no" or "stop suggesting that".
- Ask "what do you suggest?" or "why did you suggest that?". "Stop suggestions" turns them all off.
- Kinds you keep passing on go quiet by themselves. Settings (S) brings a stopped kind back.
- Deadlines and clashes need full Calendar access. Replies you sent from a mail website may not show as answered in Mail.

On the dashboard the core is green while he listens, blue while he speaks, amber while he works or waits for you, and your
own colour when idle.

### Background jobs

Say "start a job to research three laptops under 60,000 and compare them", or type it on the Jobs tab. Jarvis makes a
short plan and ticks it off while you do other things. Ask "how is the job going?", add "also check the battery life" (right
after that, or any time as "tell the job to also check ..."), or say "stop the job". When it is done he says so once, at a quiet moment, and the result waits on the Jobs tab: the answer
first, then details and sources, to copy or save as a note or file. Anything that sends, pays, deletes or runs commands
still asks you first. A job cut off by a restart is marked, and starts again only when you say so.

## Habits and daily rhythm

- **Morning card**: tasks, mail, chats, a streak line after 3 days in a row, and one new-feature tip a fortnight.
- **Good night**: say "good night" and Jarvis lists tomorrow's reminders, tasks due and overdue tasks.
- **Week recap**: ask "what did you do for me this week" for counts from the action log.
- **Exams**: reminders a week before, three days before (offers a study summary), the evening before, and the morning of.
- **Quiet hours**: spoken mail and battery news wait between 23:00 and 07:00 (changeable in the settings screen: never, 22-7, 23-7, 0-8).
- **Focus mode**: "I'm studying for two hours" holds mail and battery news for that time. The notch shows FOCUS. Reminders still ring.
- **Low battery**: one line at 20% and one at 10% while unplugged, then silent until you charge.
- **Study plan**: "make a study plan for physics, exam on the 20th" adds one dated revision task a day, up to seven.

- **Reminders**: repeating ones ("remind me every day at 7:30 to take vitamins"), snooze for the one just spoken, cancel by a few words (this also undoes the reminders Jarvis set itself), and "what is coming up" for the next few days. A reminder written in Telugu or Hindi is said in that language.
- **Pomodoro and plan my day**: "start a pomodoro" turns focus on and calls out both ends; "plan my day" picks the top three things (overdue first).
- **Wind-down**: at 22:30, if something waits tomorrow, one calm line, once a day.
- **Idea box**: "save idea: ...", "list my ideas", "what should I make next" (the oldest waiting one), "idea done". Any language.
- **Script timer**: copy a script and ask "how long is this script": words, spoken seconds, and how far it is from the 55 to 70 second short.
- **Telugu and Hindi** work for yes, no, stop, good morning, wake-word lead-ins ("హే జార్విస్"), music controls, memory recall and the offline brain's tool choice.

## Speed: what was measured and what was done

Measured live against the real Gemini API (not guessed):

- The main model answers in 0.8 to 1.4 s when it behaves, but about a quarter of single requests stall or fail (503, 504, up to 15 s). A second request fails independently of the first.
- **Racing:** if the main model has not started by 1.6 s, the same model is asked again on another key; 1.6 s later the backup model joins; then a third key. The first to start wins. Live: 8 of 8 answered, median 1.3 s.
- **Stall watchdog:** an answer that starts and then goes silent for 4 s is used as it is, or asked again once if nothing useful came. Before this, such a stall ended as a false "I cannot reach the internet".
- **Cloud ears** (Telugu through Gemini audio): attempts are staggered the same way; a stalled one is raced after 2 s. Telugu turns went from 11 to 13 s to about 2 to 3 s.
- **Telugu and Hindi voice** (measured): Gemini sends the sound faster than it plays (first sound at about 1.2 to 1.6 s, everything by about 3 s), but only sends its end-of-turn signal 4 to 5 s later. Waiting for that signal for every sentence caused the long pauses. Now each sentence is played as it arrives and ends at `generation_complete`: first sound at 2 to 3 s, no gaps. If Gemini fails or sends nothing within 9 s, the Mac voice reads just that sentence. In the settings screen the Mac voice can be chosen for everything (instant, but robotic).
- **No model at all** for plain requests: the time, the date, the battery, plan my day, what is coming up, ideas, week recap, and focus, snooze and pomodoro commands. English, Telugu and Hindi. About 0.2 s.
- `scripts/live_smoke.py` runs five read-only questions with the real model and prints the time each takes. It flags a turn slower than 8 s or one that says "cannot reach the internet". Run it after any change to the brain.

Tests never touch your real data folder (`tests/conftest.py` sends habits, the speed log, reminders and ideas to a scratch folder).

## Tests

- Everything: `.venv/bin/python -m pytest tests -q` (about 4 minutes). Tests write to a scratch folder, never to your real data.
- The real-time audio tests (barge-in over Jarvis's own voice) depend on how busy the Mac is, so they are a separate group, skipped by default: `.venv/bin/python -m pytest -m live_audio tests/test_barge.py`. Speech is cut in about 1.2 s on a quiet Mac and up to about 2.4 s when it is busy; in 2 of 16 runs under load the cut was missed. The "request is submitted" step is reported as a known limit (xfail): when Whisper drops the wake word from the mixed audio, the request is not guessed.
- On every push, GitHub Actions runs the suite on Linux (the macOS-only tests skip themselves there). The full macOS
  run is started by hand (Actions > tests > Run workflow) and runs for every release tag.
- With the real model: `.venv/bin/python scripts/live_smoke.py` (ten read-only questions with timings; BAD means slower than 8 s or a false "cannot reach the internet").

## Releasing a version
1. Put the new number in `VERSION` and describe the changes under that number in `CHANGELOG.md`.
2. Commit, then `scripts/release.sh`: runs the tests and builds `dist/jarvis-<version>.tar.gz` with its checksum.
3. `git tag v<version> && git push origin v<version>`: GitHub Actions builds the same archive and puts it on a
   draft release with the changelog entry, for you to check and publish.

## Known limits

- Hardware and real-voice paths I could only test with recorded clips: your own voice through the microphone, the Option+Space hotkey, launch at login after a restart, the packaged `dist/Jarvis.app`, the native notch shell (the equalizer strip is in the notch page and can be fed by the shell through `window.notchLevel`).
- `ears` and `brain` are saved in settings; a saved `local` brain falls back to the cloud for that run if Ollama is not ready.
- Feelings and chat ("I feel nervous about my exam", "thanks") are answered with no tools and no lookups on purpose; a request in the same sentence ("... and what is on my calendar?") gets the tools back.

## How the two original problems are fixed
1. **Jarvis answering the song lyrics.** Speech is turned into text on this Mac, and Jarvis acts only when
   that text starts with "Jarvis" (or Option+Space is held). Lyrics, videos and people nearby are dropped.
   Music control ("play", "pause", "skip", volume) is handled locally and never goes to the chat model, so
   a song starting cannot produce a reply.
2. **Not being able to interrupt.** Speech uses macOS `say` as a child process, so it can be killed
   mid-word. While Jarvis speaks it keeps checking the microphone for "Jarvis". "Jarvis, stop",
   Option+Space, or Stop All kills speech and cancels the running command at once.

Details and measured numbers are in "How the wake word and barge-in work" below.

## Permission levels
- **Level 1, just do it:** harmless reads such as the time, the weather, listing tasks, playing music.
- **Level 2, do it and tell you:** reversible changes such as adding a task, moving a window, setting volume.
- **Level 3, ask first:** anything destructive or hard to undo, such as deleting or overwriting files. Jarvis
  says what it wants to do, the dashboard shows Allow/Deny, and you can answer "Jarvis, yes" or "Jarvis, no".
  No answer within 60 s counts as no.

Some limits hold at every level:
- Web pages are read from the public internet only; addresses on this Mac or the home network are refused.
- File tools stay inside your home folder, never read files of keys or logins (`.env`, SSH keys, tokens), and never
  create files in, or move files into or out of, `~/Library` or hidden folders (a file there could run code at login,
  and moving one out would take it past these rules). Reading any other file there (shell settings, history, an app's
  data) asks first, because what is read is sent to the model. Files you drop on the dashboard, Messages attachments
  and iCloud or other synced drives are not affected.
- Sending (mail, messages), deleting and shell commands always ask.

## Where things live
- Data: `~/Library/Application Support/Jarvis` (tasks, settings, action log, window pid)
- Logs: `~/Library/Logs/Jarvis/jarvis.log` (rotating), plus `launchd.out.log` / `launchd.err.log` when run at login

## Why this stack
- **Python backend + Anthropic SDK tool use:** one language for audio, macOS scripting and the Claude API.
- **Local web page over WebSocket, served by the backend, instead of Tauri/Electron:** no Node or Rust build,
  one process, and the same page works in a native pywebview window or any browser.
- **mlx-whisper** (Apple Silicon) and **sherpa-onnx** (Intel): fast local speech-to-text, so audio stays on the Mac.
- **openWakeWord:** wake word detection fully offline.
- **macOS `say`:** speech that can be killed mid-word.
- **rumps:** a small, dependable menu bar wrapper.
- **launchd LaunchAgent:** the standard way to start at login and restart after a crash.

## Troubleshooting
- *Menu bar icon missing:* check the log; run `scripts/run.sh --no-menubar` to see if the rest starts.
- *Hotkey does nothing:* add the host app under Accessibility and Input Monitoring, then restart Jarvis.
- *"voice part NOT running":* usually no microphone permission or no input device; Jarvis keeps running without voice.
- *No answers:* run `scripts/doctor.sh --online`, and check `ANTHROPIC_API_KEY` in `.env` and your account's credit.
- *Port busy:* `scripts/run.sh --port 8800`.
- *Dashboard window blank:* Jarvis was not running when it opened; open it again from the menu.
- *Permission toggled but still "missing":* quit and restart the host app.
- Tests: `.venv/bin/python -m pytest tests/test_app.py`.


## How the wake word and barge-in work (as built and measured)

- **The gate is the transcript.** Every stretch of speech the microphone picks up is turned into text on this Mac (about 0.15 seconds each). Jarvis acts only if that text **starts with "Jarvis"** (or "Hey Jarvis"), or if push-to-talk is held. Everything else is dropped and never leaves the Mac.
- **Why not the wake-word model alone.** The openWakeWord "hey jarvis" model scored real wake phrases at only 0.009 to 0.08 when played through the Mac speakers into the Mac microphone, so it is loaded but not relied on.
- **While music or video plays, or Jarvis is talking,** only the exact word "Jarvis" counts (no near-matches), and Jarvis's own speech is never treated as a command.
- **Barge-in.** While Jarvis talks, the last 2.4 seconds of microphone audio are checked about three times a second. If "Jarvis" is in it, speech is killed at once (the `say` process is terminated mid-word; measured 1.4 ms). "Jarvis, stop" then just stops; "Jarvis, <new request>" starts the new request.
- **Measured:** on real speaker-to-microphone recordings mixed over speech, talking stopped about 1.0 to 1.2 seconds after the user *started* saying "Jarvis, stop" (roughly as the phrase ends). Option+Space and the Stop All button are instant.
- **Not yet measured:** a real human voice, a real Indian-English accent, and real music from the speakers. All voice tests used macOS `say` voices.
- **Earbuds:** if sound plays through earbuds, the Mac microphone does not hear Jarvis or the music at all, which makes both problems easier.


## Which model thinks for Jarvis

- **Claude** (default when `ANTHROPIC_API_KEY` is in `.env`): `claude-opus-5-5`, set with `JARVIS_MODEL`.
- **Gemini** (used automatically when there is a `GEMINI_API_KEY` and no Anthropic key): `gemini-3.5-flash-lite`, set with `JARVIS_GEMINI_MODEL`. In testing on this key it answered in 0.5 to 1 second while most other Gemini models returned "overloaded" errors, so two backup models are tried if it fails.
- Force one with `JARVIS_PROVIDER=claude` or `JARVIS_PROVIDER=gemini`.
- A Gemini key cannot be used for Claude, or the other way round: they are separate services.
- On Gemini there is no built-in web search tool; "search the web" opens the results in the browser.
