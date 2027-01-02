# Feature map

What Jarvis does, seen from the user's side, and the tests that guard each part. Before and after any change,
check that every line here still holds. If a change touches a feature, its tests must still pass, and a new
feature gets a line here and a test.

Run everything with `scripts/check.sh`. The [full guide](docs/GUIDE.md) has the details of each feature.

| Feature | What the user sees | Main code | Tests |
|---|---|---|---|
| Wake word | Acts only on speech that starts with "Jarvis"; songs, videos and people nearby are ignored | `jarvis/voice/wake.py`, `jarvis/voice/stt.py` | `test_voice.py`, `test_echo.py`, `test_audit_voice.py` |
| Push-to-talk | Hold Control+Space (or Option+Space) to talk without the name | `jarvis/voice/hotkey.py` | `test_voice.py` |
| Interrupt | "Jarvis, stop", or talking over him, cuts his speech at once | `jarvis/voice/controller.py` | `test_barge.py`, `test_cutin.py` |
| Conversation mode | After an answer, keep talking for 25 s without the name | `jarvis/conversation.py` | `test_voice.py`, `test_fix_voice.py` |
| Answers | Questions answered by Claude, Gemini or a local model, with fallbacks if one is down | `jarvis/brain.py`, `jarvis/gemini_brain.py`, `jarvis/agents.py` | `test_brain.py`, `test_hedge.py`, `test_stall.py`, `test_fix_core.py`, `test_localroute.py` |
| Instant answers | Time, date, battery and similar answered with no model in about 0.2 s | `jarvis/instant.py`, `jarvis/fastinfo.py` | `test_instant.py`, `test_fastinfo.py` |
| Voice | Speaks with the local Kokoro voice, or the Gemini or Mac voice | `jarvis/voice/kokoro.py`, `jarvis/voice/tts.py` | `test_voice.py`, `test_fix_voice.py`, `test_audit_voice.py`, `test_voices.py` |
| Telugu and Hindi | Understands and answers in Telugu and Hindi | `jarvis/voice/geminiears.py`, `jarvis/textnorm.py` | `test_geminiears.py`, `test_textnorm.py`, `test_indic_fastpath.py`, `test_indic_voice.py` |
| Music | Play, pause, skip and volume, handled on the Mac | `jarvis/tools/music.py`, `jarvis/tools/media_control.py` | `test_tools.py`, `test_music_indic.py`, `test_fix_services.py` |
| Apps, files, windows | Opens apps, handles files, moves windows | `jarvis/tools/apps.py`, `jarvis/tools/files.py`, `jarvis/tools/windows.py` | `test_tools.py`, `test_windows.py`, `test_audit_tools_sys.py` |
| Tasks and reminders | Adds tasks, sets one-off and repeating reminders, snooze and cancel | `jarvis/tasks.py`, `jarvis/reminders.py` | `test_repeat.py`, `test_reminder_delivery.py`, `test_day.py` |
| Morning briefing and good night | "Good morning" gives the day; "good night" lists tomorrow | `jarvis/brief.py`, `jarvis/tools/night.py` | `test_tools.py`, `test_night.py`, `test_routines.py` |
| Habits | Focus mode, quiet hours, pomodoro, wind-down, low-battery notes | `jarvis/habits.py`, `jarvis/winddown.py`, `jarvis/batterywatch.py` | `test_habits.py`, `test_winddown.py`, `test_batterywatch.py` |
| Exams and study plans | Reminders before an exam, and a day-by-day plan | `jarvis/tools/exams.py` | `test_exams.py` |
| Mail | Says when important mail arrives; reads mail accounts read-only | `jarvis/mailwatch.py`, `jarvis/tools/mail.py`, `jarvis/emailaccounts.py` | `test_inbox.py`, `test_fix_messaging.py`, `test_unimail_read.py`, `test_emailaccounts.py` |
| Messages and away mode | Reads WhatsApp and Instagram; drafts replies while you are out, sends only after you say yes | `jarvis/tools/whatsapp.py`, `jarvis/away.py` | `test_fix_messaging.py`, `test_chatguard.py` |
| Suggestions | "Jarvis noticed": useful offers from the calendar and tasks, nothing done without a yes | `jarvis/suggestions.py` | `test_up_useful.py`, `test_glance.py` |
| Background jobs | "Start a job to …" runs a plan while you do other things | `jarvis/jobs.py`, `jarvis/jobtalk.py` | `test_jobs.py`, `test_up_jobs.py` |
| Learned tasks | Offers to remember a job that worked, and replays it | `jarvis/recipes.py` | `test_recipes.py`, `test_recipe_replay.py` |
| Memory | Remembers facts about you, and recalls old chats | `jarvis/memory.py`, `jarvis/chatlog.py` | `test_memory.py`, `test_memory_sense.py`, `test_audit_state.py` |
| Web pages | Reads public pages and prices; closes the tabs it opened | `jarvis/web`, `jarvis/tools/livepage.py`, `jarvis/tabs.py` | `test_web_reader.py`, `test_fix_web.py`, `test_fix_gates.py`, `test_browser_pick.py` |
| Phone | Notifications on Android, and phone control over USB | `jarvis/phone.py`, `jarvis/tools/android.py` | `test_phone.py`, `test_android.py` |
| Dashboard | Live page at http://127.0.0.1:8765/, with settings and diagnostics | `jarvis/server.py`, `jarvis/settings.py` | `test_server.py`, `test_settings_api.py`, `test_status.py` |
| Notch and menu bar | Status in the menu bar, and a small panel in the notch | `jarvis/menubar.py`, `notch/` | `test_app.py` |
| Light mode | Less work on small, hot or battery-saving Macs, no feature switched off | `jarvis/light.py`, `jarvis/power.py` | `test_light.py`, `test_up_engine.py` |
| Offline | Moves to the local model when the internet drops, and back; nothing goes to Gemini while on it | `jarvis/netwatch.py`, `jarvis/ollama_brain.py` | `test_netwatch.py`, `test_audit_local.py` |
| Costs and backups | "How much have I spent?"; back up and restore your data | `jarvis/usage.py`, `jarvis/backup.py` | `test_usage.py`, `test_backup.py` |
| Safety | Sending, deleting, paying and shell commands always ask first; files stay in your home folder, keys are never read, and other hidden or Library files are read only after a yes | `jarvis/approvals.py`, `jarvis/tools/riskwords.py`, `jarvis/tools/files.py` | `test_guard.py`, `test_fix_gates.py`, `test_fix_shell.py`, `test_up_final.py`, `test_keystore.py`, `test_audit_permissions.py` |
| Setup | `scripts/install.sh` and `scripts/doctor.sh` set up and check the install | `scripts/`, `jarvis/doctor.py` | `test_install_env.py`, `test_doctor.py`, `test_audit_install.py` |
| Nothing private in the repo | No keys, personal data or real paths are committed | — | `test_no_private_data.py` |

Fixes from past code reviews each have a test that would have caught the bug: `tests/test_review_pass*.py`,
`tests/test_review_check20.py` and `tests/test_gemini_review.py`. Never delete or weaken one of them to make a
change pass.
