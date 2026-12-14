"""Restart the installed monitor from this checkout, outside the invoking shell."""

import asyncio
import os
import plistlib
import subprocess
import sys
import tempfile
import time

from iterm_agents.autolaunch import autolaunch_script_path, build_autolaunch_script
from iterm_agents.recovery import live_monitor_url, runtime_path

wrapper = autolaunch_script_path()
expected, _ = build_autolaunch_script(launch_mode="binary")
if wrapper.read_text() != expected:
    sys.exit("Expected the managed AutoLaunch wrapper for this Python installation.")

domain = f"gui/{os.getuid()}"
label = "dev.iterm-agents.monitor"
runtime = runtime_path()
runtime.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
log = str(runtime.with_name("monitor.log"))
job = {
    "Label": label,
    "ProgramArguments": [sys.executable, "-u", str(wrapper)],
    "RunAtLoad": True,
    "StandardOutPath": log,
    "StandardErrorPath": log,
}
# The wrapper bounds retries. A KeepAlive job would also restart after quitting iTerm2.
with tempfile.NamedTemporaryFile(suffix=".plist") as plist:
    plistlib.dump(job, plist)
    plist.flush()
    subprocess.run(["launchctl", "bootout", f"{domain}/{label}"], stderr=subprocess.DEVNULL)
    pattern = "bin/iterm-agents$"
    subprocess.run(["pkill", "-f", pattern])
    for _ in range(50):
        if subprocess.run(["pgrep", "-f", pattern], stdout=subprocess.DEVNULL).returncode == 1:
            break
        time.sleep(0.1)
    else:
        sys.exit("Previous monitor did not stop.")
    subprocess.run(["launchctl", "bootstrap", domain, plist.name], check=True)

deadline = time.monotonic() + 20
while time.monotonic() < deadline:
    try:
        print(f"Monitor ready ({asyncio.run(live_monitor_url())})")
        break
    except RuntimeError:
        time.sleep(0.25)
else:
    sys.exit(f"Monitor did not respond. Check {log}")
