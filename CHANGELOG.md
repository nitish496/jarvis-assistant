# Changelog

All notable changes to Jarvis. Versions follow [semantic versioning](https://semver.org): the first number goes up
when something you rely on changes, the second for new features, the third for fixes. The version is in `VERSION`.

## [Unreleased]

### Added
- **Suggestions ("Jarvis noticed"):** time for a deadline in a gap that is really free, calendar clashes, what goes with
  your next class or meeting, replies you owe, a task that slipped. Found on your Mac without a model. Each has a reason
  and one action that runs only on your yes; reply drafts are held, never sent. At most two a day are spoken, and kinds
  you keep passing on go quiet. Say "what do you suggest?", "stop suggesting that" or "stop suggestions".
- **Background jobs you can follow:** a plan with done, current and next steps, the running time and what a job waits for;
  a readable result with safe source links, Copy, Save as note and Save as file; "how is the job going?", "also check ...",
  "stop the job", "start the job again". The line about a finished or waiting job is held through quiet hours and focus.
- **Light mode:** less work and heat on small, hot or low-power Macs, with every feature kept. The dashboard's picture
  stands still while nothing happens. Automatic; Settings > Heat
  and battery changes it.
- **Intel Macs:** the installer accepts them, with speech recognition made for their processor.
- **The look:** green while Jarvis listens, blue while he speaks, amber while he works; a live wave of the voice; the
  morning briefing as cards that slide in; due badges on tasks; plain words when this Mac needs attention.

### Security
- Running commands, sending, paying and deleting through the keyboard, menus or clicks now ask first, and are never
  learned as "no need to ask". Questions show the full command or message and the real recipient. Jarvis cannot
  answer its own questions. A yes only covers what was shown: if the chat, the page, the button or the held reply
  changed meanwhile, nothing happens. Return on chat and mail web pages asks too.
- Mail servers must have a valid certificate before the password is sent.
- File safety rules hold however a folder name is capitalised or typed. Pages opened in Safari to be read must be
  public ones. The dashboard cannot be embedded in another web page.
- Sending a message to the Claude desktop app, including a Claude Code session, asks first every time (so does
  Return typed into it). "Make a video" asks too, twice when the session has to be compacted first.
- Reading a file in a hidden or Library folder (shell settings, history, app logins) asks first, and nothing is moved
  out of those folders: moving `~/.config` to the Desktop used to make its logins readable.
- `python -m jarvis.phone setup` makes long random names for the phone link.
- On the local model nothing is sent to Gemini any more: screen and file viewing are refused (a WhatsApp chat is
  not opened, so it is not marked read), the Gemini voice gives way to the Mac voice, speech is not uploaded and
  live mode does not start. Before, all of these still went to Google after "nothing I think about leaves this Mac".

### Fixed
- **Installing:** Apple Silicon Macs older than macOS 14 are told so instead of failing while packages install; the
  installer asks for a Gemini key when you skip the Anthropic one; a blank or mistyped number in `.env` no longer
  stops Jarvis starting; the doctor names such lines and keys with a note left after them.
- **When something is wrong:** no credit, an unknown model or a refused key are said in those words; a missing or
  silent `adb` no longer gives a raw error or hangs; if another program holds the dashboard's port, its page is not
  opened as Jarvis's. One damaged entry in the reminders file no longer silences the others or repeats.
- **Messages and mail:** a message goes only to the chat you named (two matches are asked about); a leftover draft is
  never sent along; a Stop during a send can no longer lead to a second one; held replies and listed mails keep
  their numbers; phone messages sent while the link was down are picked up.
- **Heat:** the microphone check no longer starts `system_profiler` every ten seconds; the resting dashboard draws half as
  often; the hidden memory picture does no work; the voice no longer keeps processor threads spinning while they wait.
- **Voice:** reminders are no longer held back after a voice turn; hold-to-talk answers a waiting question, ends on
  release even in a noisy room and is capped at 30 seconds; the microphone stays off after MIC OFF; a lost sound
  device no longer silences Jarvis; one-word Telugu and Hindi answers count.
- **Thinking:** requests that interrupt each other no longer mix; switching to the local model holds; works with Claude
  Opus 5.6 and Sonnet 5.6 at the right prices; new API keys work without a restart; jobs that hit their limit say so;
  memory keeps facts about family apart from yours and accepts corrected dates.
- **Reminders and calendar:** "every Monday" and "weekdays" come on those days; repeating calendar events are read, once
  Calendars access is allowed.
- **Apps, browser and phone:** no more typing into the wrong box, pressing a shorter menu item or quitting the wrong
  app; phone taps never use an old screen; "stop the song" works for Chrome and Spotify; trashing an alias leaves the
  original; a copied image survives a paste.
- **Dashboard:** an interrupted reply no longer swallows the next one; Undo takes back everything still waiting; text
  typed while Jarvis is offline is kept; files can be dropped anywhere; the notch does not take the keyboard when it
  opens by itself.
- Damaged data files are kept aside (`*.bad`) and you are told, instead of being overwritten.

## [1.0.0] - 2026-12-16

The first version made to be installed by other people.

### New
- **What Claude costs:** Jarvis counts the tokens of every answer and prices them per model. Ask "how much have I
  spent?" for this month and today. Set `JARVIS_MONTHLY_BUDGET` (US dollars) and Jarvis tells you at 80%, then
  answers with the smaller, cheaper model until the month ends. The dashboard's diagnostics show the totals.
- **Setup check:** `scripts/doctor.sh` lists what is ready and what to fix (packages, settings file and its
  permissions, keys, voice, data folder, port, macOS permissions); `--online` also checks the Anthropic key.
- **Backup and restore:** "Jarvis, back up my data" or `python -m jarvis.backup` saves memory, tasks, reminders,
  recipes, habits and settings to one private zip in Documents/Jarvis Backups (never your keys);
  `python -m jarvis.backup restore <zip>` puts it back on a new Mac, after saving what was there.

### Install and release
- One-step install: `scripts/install.sh` checks the Mac, makes the Python environment, installs the packages, asks
  your first name and API key and writes `.env` (all at once, readable only by you; stopping half-way leaves
  nothing behind, so it asks again next time), and offers to download the voice.
- `scripts/get_voice.sh` downloads the Kokoro voice and checks each file against its known checksum.
- `VERSION` file; `python -m jarvis.app --version`; the dashboard's diagnostics show the version; the app bundle
  built by `scripts/make_app.sh` carries it.
- `scripts/release.sh` builds the release archive and its checksum; pushing a `v*` tag builds it in GitHub Actions
  and puts it on a draft release.
- Continuous integration: every push runs the test suite on Linux; the full macOS run is started by hand or by a
  release tag.

### Safety
- Reading web pages: public internet pages only. Addresses on the Mac itself, the home network (router, printer,
  NAS), link-local and cloud metadata addresses are refused, also when a page redirects there or a name points there.
- File tools never read files of keys or logins (`.env` files, GitHub and package tokens, private keys).
- Creating or moving files never goes into `~/Library` or hidden folders, where a new file would run code at the
  next login.
- Viewing a file with Gemini has the same limits as the other file tools.
- Browser: clicking an unnamed control asks first; anything uncertain after pressing send is reported as
  "could not tell whether it was sent", so nothing is sent twice; the question before sending says what it sends.
- Recipes are never replayed blind when a step clicks the screen, needs your OK or carries a date.
- One held away-mode reply or prepared draft is never sent twice, however quickly it is approved again.

### Fixes
- About seventy fixes from repeated full reviews, among them: a server failover keeps the job it is doing; the
  start-up briefing waits for your own request instead of cutting it off, and falls back to the short briefing
  when the full one fails; recipes live in the data folder (an update never replaces them) and older ones are
  moved there; long recipe names no longer overwrite each other; live voice mode runs what normal Jarvis runs
  without asking; standing jobs and reminders keep what is still open when the lists are trimmed; the mail and
  Instagram readers pick the right conversation; Claude Code watch says only the words of the turn that ended.
- The start-up briefing no longer interrupts Jarvis speaking or a question waiting for your OK, and one that
  fails is not marked as given. Switching to the local model when the network drops no longer freezes Jarvis.
- Restore notices Jarvis running on any port, and gives back the data exactly as it was in the backup (what was
  added since is kept in the safety copy). A damaged recipe or skill file no longer stops Jarvis from starting.
- A held away-mode reply sent while new ones are drafted is not offered again; old drafts still waiting are never
  dropped to make room. Viewing a file on an external drive or a mail attachment works again.
- The release workflow refuses a tag that does not match `VERSION`.
- Viewing files from a backup disk skips its hidden and Library folders (keys, logins); restore refuses a backup
  with unsafe or no files instead of wiping data; short requests like "an explanation of this contract" are no
  longer sent to the small model.
