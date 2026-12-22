"""Fixes to the dashboard, the notch and the shell scripts (WEB-1..15, and the full approval text on screen).
The scripts are run for real in a scratch copy, with stand-ins for the macOS programs. The page fixes need a
browser to exercise, so here they are only pinned down in the source."""
import os
import plistlib
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / "jarvis" / "web"
bash = pytest.mark.skipif(not shutil.which("bash"), reason="needs bash")


def read(*parts):
    return ROOT.joinpath(*parts).read_text(encoding="utf-8")


def stub(path: Path, body: str):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("#!/bin/sh\n" + body + "\n")
    path.chmod(0o755)


def project(tmp_path, name, *files):
    root = tmp_path / name
    for f in files:
        (root / f).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(ROOT / f, root / f)
    return root


def run(cmd, tmp_path, cwd=None, **env):
    env = {**os.environ, "HOME": str(tmp_path / "home"), "PATH": f"{tmp_path / 'bin'}:{os.environ['PATH']}", **env}
    return subprocess.run(cmd, cwd=cwd, env=env, capture_output=True, text=True, timeout=30)


# ---------------------------------------------------------------- scripts

@bash
def test_launch_agent_plist_survives_xml_characters_in_the_folder_name(tmp_path):
    root = project(tmp_path, "R&D <jarvis>", "scripts/install_launch_agent.sh",
                   "packaging/com.jarvis.assistant.plist.template")
    stub(root / ".venv/bin/python", "exit 0")
    stub(tmp_path / "bin" / "plutil", "exit 0")
    r = run(["bash", str(root / "scripts/install_launch_agent.sh"), "--dry-run", str(tmp_path / "out")], tmp_path)
    assert r.returncode == 0, r.stderr
    plist = plistlib.loads((tmp_path / "out/com.jarvis.assistant.plist").read_bytes())
    assert plist["ProgramArguments"] == [str(root / ".venv/bin/python"), "-m", "jarvis.app", "--open"]
    assert plist["WorkingDirectory"] == str(root)


@bash
def test_app_launcher_keeps_a_strange_folder_name_as_text(tmp_path):
    root = project(tmp_path, 'my "$(touch PWNED)" `jarvis`', "scripts/make_app.sh", "VERSION")
    stub(root / ".venv/bin/python", 'pwd > "$HOME/ran_in"')          # also stands in for the icon step
    for tool in ("plutil", "codesign", "git"):
        stub(tmp_path / "bin" / tool, "exit 0")
    (tmp_path / "home").mkdir()
    r = run(["bash", str(root / "scripts/make_app.sh")], tmp_path, cwd=tmp_path)
    assert r.returncode == 0, r.stderr
    r = run(["bash", str(root / "dist/Jarvis.app/Contents/MacOS/Jarvis")], tmp_path, cwd=tmp_path)
    assert r.returncode == 0, r.stderr
    assert (tmp_path / "home/ran_in").read_text().strip() == str(root)
    assert not list(tmp_path.rglob("PWNED"))


def train(tmp_path, lora_body, has_mlx=True, **env):
    root = project(tmp_path, "p", "scripts/train_local.sh")
    (root / "models/train").mkdir(parents=True)
    (root / "models/train/train.jsonl").write_text("{}")
    stub(root / ".venv/bin/python", f'''
if [ "$2" = "import mlx_lm" ]; then exit {0 if has_mlx else 1}; fi
if [ "$2" = "mlx_lm" ]; then {lora_body}; exit; fi
case "$2" in *TUNED_BASE*) echo base ;; "print("*) echo halved ;; esac''')
    stub(tmp_path / "bin" / "ollama", "exit 0")
    r = run(["sh", "scripts/train_local.sh"], tmp_path, cwd=root, REST="0", **env)
    return r, root / "models/jarvis-lora"


@bash
def test_training_without_mlx_lm_leaves_the_learning_rate_alone(tmp_path):
    r, out = train(tmp_path, "exit 1", has_mlx=False)
    assert r.returncode != 0 and "mlx-lm" in r.stdout
    assert not (out / "lr").exists()


@bash
def test_a_crash_does_not_slow_the_training_but_bad_numbers_do(tmp_path):
    r, out = train(tmp_path / "crash", "echo 'out of memory'; exit 1")
    assert r.returncode == 1 and not (out / "lr").exists()
    r, out = train(tmp_path / "nan", "echo 'Iter 50: Train loss nan'")
    assert r.returncode == 1 and (out / "lr").read_text().strip() == "halved"


@bash
def test_a_four_digit_chunk_is_kept(tmp_path):
    r, out = train(tmp_path, 'echo ok; touch models/jarvis-lora/0001000_adapters.safetensors', CHUNK="1000", TOTAL="1000")
    assert r.returncode == 0, r.stdout + r.stderr
    assert (out / "step_1000.safetensors").exists()


@bash
def test_split_runner_works_without_timeout(tmp_path):
    root = project(tmp_path, "p", "scripts/test_split.sh")
    (root / "tests").mkdir()
    (root / "tests/test_x.py").write_text("")
    stub(root / ".venv/bin/python", "echo 1 passed")
    # a PATH like stock macOS: the usual tools, but no timeout and no gtimeout
    for tool in ("bash", "dirname", "tail", "basename"):
        (tmp_path / "bin").mkdir(exist_ok=True)
        (tmp_path / "bin" / tool).symlink_to(shutil.which(tool))
    r = run([shutil.which("bash"), str(root / "scripts/test_split.sh")], tmp_path, PATH=str(tmp_path / "bin"))
    assert r.returncode == 0 and "ok: test_x.py" in r.stdout, r.stdout + r.stderr


# ---------------------------------------------------------------- the pages (source checks)

def test_the_full_approval_text_is_shown_as_text_everywhere():
    for page, js in (("index.html", "app.js"), ("notch.html", "notch.js")):
        assert 'id="ask-d"' in read("jarvis", "web", page)
        code = read("jarvis", "web", js)
        assert ".detail" in code and "d.textContent = more" in code and "innerHTML = more" not in code
    assert "${esc(a.detail)}" in read("jarvis", "web", "jobs.js")
    assert "white-space: pre-wrap" in read("jarvis", "web", "style.css").split(".ask-d, .draft-detail")[1].split("}")[0]


@pytest.mark.parametrize("js", ["app.js", "notch.js"])
def test_pages_end_a_cut_off_reply_release_the_mic_and_keep_unsent_text(js):
    code = (WEB / js).read_text(encoding="utf-8")
    assert "if (mine && !asks.size) endLive();" in code and 'case "stop": endLive();' in code
    assert 'addEventListener("blur", () => ptt(false))' in code and "if (document.hidden) ptt(false)" in code
    assert "return true; }" in code                                   # send() says whether it went


def test_dashboard_small_fixes():
    app, jobs, layout = read("jarvis/web/app.js"), read("jarvis/web/jobs.js"), read("jarvis/web/layout.js")
    assert "INPUT|TEXTAREA|SELECT" in app                              # WEB-10
    assert 'row("provider", d.provider || "?")' in app                 # WEB-9
    assert 'window.addEventListener("drop"' in app                     # WEB-8
    assert "function patch(parent, rows)" in jobs and "needs.innerHTML" not in jobs     # WEB-4
    assert "undoAll" in jobs                                           # WEB-5
    assert "clamp(o.right)" in layout and '"resize"' in layout         # WEB-11


def test_notch_releases_its_hold_and_only_the_mouse_takes_the_keyboard():
    js, swift = read("jarvis/web/notch.js"), read("notch/JarvisNotch.swift")
    assert js.count("native({ hold") == 1 and "function updateHold()" in js             # WEB-7
    assert swift.count("NSApp.activate(") == 1 and "func takeFocus()" in swift           # WEB-2
    assert "NSApp.deactivate()" in swift and "s.measure()" in swift                      # WEB-14
