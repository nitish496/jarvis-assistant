# Jarvis

**A voice assistant for your Mac. Say "Jarvis" and ask.**

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
![macOS 14+ (13+ on Intel)](https://img.shields.io/badge/macOS-14%2B_(Intel_13%2B)-black?logo=apple)
![Python 3.12](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)

[![Jarvis launch video](docs/jarvis-launch.gif)](docs/jarvis-launch.mp4)

<sub>Click the clip to watch it with sound.</sub>

[Quick start](#get-started) · [Full guide](docs/GUIDE.md) · [Feature map](FEATURE_MAP.md)

| Input | What Jarvis can do |
| --- | --- |
| Wake word or push-to-talk | Ask a question or request an action hands-free. |
| Dashboard and notch | See what it heard, review activity, and change settings. |
| Confirmation prompt | Review sensitive actions before approval. |

## What it does

- 🎙️ **Talk to it.** Say "Jarvis, …" or hold **Control+Space**. Talk over it to interrupt.
- 🎵 **Runs your Mac.** Music, apps, files, windows and volume.
- 📅 **Keeps your day.** Reminders, tasks, calendar and a morning briefing.
- 📬 **Watches your mail.** Says when something important arrives.
- 🖥️ **Shows everything.** A live dashboard, plus a small panel in the notch.
- 🔒 **Asks first.** Nothing is sent, deleted or run without your OK.

## Get started

You need a Mac (macOS 14 or newer on Apple Silicon, 13 on Intel), [uv](https://docs.astral.sh/uv/) (`brew install uv`) and an
Anthropic or Gemini API key.

```bash
git clone https://github.com/nitish496/jarvis-assistant.git
cd jarvis-assistant
scripts/install.sh   # asks your name and API key, sets everything up
scripts/run.sh       # starts Jarvis and opens the dashboard
```

Then say **"Jarvis, good morning."**

macOS will ask for microphone and other permissions the first time. Something not working? Run
`scripts/doctor.sh` and it tells you what to fix.

## Learn more

The [full guide](docs/GUIDE.md) covers permissions, settings, languages, the phone, privacy, tests and
troubleshooting.

## Contributing

Issues and pull requests are welcome. Run the tests first (`.venv/bin/python -m pytest tests -q`), and never
commit a `.env` file or API keys.

## License

[MIT](LICENSE). Use it, change it, share it. Credits for ideas it builds on are in [NOTICE.md](NOTICE.md).
