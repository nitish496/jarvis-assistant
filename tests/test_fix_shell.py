"""registry._sh_sync: output that is not UTF-8, and stopping everything a timed-out command started (T26, T27)."""
import subprocess
import sys
import time

from jarvis.tools import registry


def test_output_that_is_not_utf8_is_still_a_success():
    code, out = registry._sh_sync([sys.executable, "-c", "import sys; sys.stdout.buffer.write(b'caf\\xe9 ok')"], 10, None)
    assert code == 0 and out.startswith("caf") and out.endswith("ok")


def test_a_timed_out_command_takes_its_children_with_it(tmp_path, monkeypatch):
    real = subprocess.Popen                                   # no zsh on the test machine: sh reads the same line
    monkeypatch.setattr(registry.subprocess, "Popen",
                        lambda args, **k: real(["/bin/sh", "-c", args[-1]] if args[0] == "/bin/zsh" else args, **k))
    late = tmp_path / "late"
    t = time.time()
    assert registry._sh_sync([], 0.2, f"(sleep 0.6; touch '{late}') & sleep 5") == (124, "timed out")
    assert time.time() - t < 2
    time.sleep(0.7)
    assert not late.exists()
