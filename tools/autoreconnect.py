"""
Roblox auto-reconnect.

Watches the Roblox client and puts you back into the game when:
  - the Roblox window/process closes or crashes;
  - the client shows a disconnect (kick, error 277, lost connection, server shutdown),
    detected from Roblox's own log files;
  - the client stops writing to its log for too long (frozen), if --freeze-timeout is set.

Then it closes the stuck client and rejoins the same game (or private server).

Requirements: Windows (or macOS), Python 3.9+, and:  pip install psutil

Usage:
  python autoreconnect.py --place 1234567890
  python autoreconnect.py --place 1234567890 --private-code ABCDEF123
  python autoreconnect.py --link "https://www.roblox.com/share?code=...&type=Server"
  python autoreconnect.py --place 1234567890 --check 5 --freeze-timeout 300 --webhook https://discord.com/api/webhooks/...

Stop it with Ctrl+C.

Note: auto-rejoining to stay AFK can go against the rules of some games and Roblox's
Terms of Use. Use it at your own risk.
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import subprocess
import sys
import time
import urllib.parse
import urllib.request
from datetime import datetime
from pathlib import Path

try:
    import psutil
except ImportError:
    sys.exit("Lipsește psutil. Instalează-l cu:  pip install psutil")

SYSTEM = platform.system()

PROCESS_NAMES = {
    "Windows": {"RobloxPlayerBeta.exe"},
    "Darwin": {"RobloxPlayer", "Roblox"},
}.get(SYSTEM, {"RobloxPlayerBeta.exe"})

# Lines Roblox writes to its client log when the connection to the server is gone.
DISCONNECT_MARKERS = (
    "Lost connection with reason",
    "Sending disconnect with reason",
    "Disconnection Notification",
    "ID_CONNECTION_LOST",
    "ID_DISCONNECTION_NOTIFICATION",
    "Connection lost",
    "[FLog::Network] Client:Disconnect",
)


def log(msg: str) -> None:
    print(f"[{datetime.now():%H:%M:%S}] {msg}", flush=True)


def logs_dir() -> Path | None:
    if SYSTEM == "Windows":
        base = os.environ.get("LOCALAPPDATA")
        return Path(base) / "Roblox" / "logs" if base else None
    if SYSTEM == "Darwin":
        return Path.home() / "Library" / "Logs" / "Roblox"
    return None


def newest_client_log(since: float) -> Path | None:
    """Newest Player log file modified after `since` (the time we launched)."""
    d = logs_dir()
    if not d or not d.is_dir():
        return None
    candidates = [
        p for p in d.glob("*.log")
        if "Studio" not in p.name and p.stat().st_mtime >= since - 5
    ]
    return max(candidates, key=lambda p: p.stat().st_mtime, default=None)


def roblox_processes() -> list[psutil.Process]:
    procs = []
    for p in psutil.process_iter(["name"]):
        try:
            if p.info["name"] in PROCESS_NAMES:
                procs.append(p)
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            pass
    return procs


def kill_roblox() -> None:
    procs = roblox_processes()
    for p in procs:
        try:
            p.terminate()
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            pass
    _, alive = psutil.wait_procs(procs, timeout=8)
    for p in alive:
        try:
            p.kill()
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            pass


def build_uri(args: argparse.Namespace) -> str:
    if args.link:
        return args.link
    params = {"placeId": str(args.place)}
    if args.private_code:
        params["linkCode"] = args.private_code
    return "roblox://experiences/start?" + urllib.parse.urlencode(params)


def open_uri(uri: str) -> None:
    if SYSTEM == "Windows":
        os.startfile(uri)  # type: ignore[attr-defined]
    elif SYSTEM == "Darwin":
        subprocess.Popen(["open", uri])
    else:
        subprocess.Popen(["xdg-open", uri])


def notify(webhook: str | None, text: str) -> None:
    if not webhook:
        return
    try:
        req = urllib.request.Request(
            webhook,
            data=json.dumps({"content": text}).encode(),
            headers={"Content-Type": "application/json", "User-Agent": "roblox-autoreconnect"},
        )
        urllib.request.urlopen(req, timeout=10).close()
    except Exception as e:  # webhook failures must never stop the watcher
        log(f"Webhook-ul nu a mers: {e}")


class LogWatcher:
    """Follows the client log written after launch and reports disconnect lines."""

    def __init__(self, launched_at: float):
        self.launched_at = launched_at
        self.path: Path | None = None
        self.pos = 0

    def check(self) -> str | None:
        if self.path is None:
            self.path = newest_client_log(self.launched_at)
            if self.path is None:
                return None
            self.pos = 0
        try:
            with self.path.open("r", encoding="utf-8", errors="ignore") as f:
                f.seek(self.pos)
                chunk = f.read()
                self.pos = f.tell()
        except OSError:
            return None
        for line in chunk.splitlines():
            if any(m in line for m in DISCONNECT_MARKERS):
                return line.strip()[-200:]
        return None

    def seconds_since_write(self) -> float | None:
        if self.path is None:
            return None
        try:
            return time.time() - self.path.stat().st_mtime
        except OSError:
            return None


def launch(uri: str, wait: int) -> LogWatcher:
    launched_at = time.time()
    log("Pornesc Roblox și intru în joc...")
    open_uri(uri)
    # Give the client time to start before we judge it.
    deadline = time.time() + wait
    while time.time() < deadline:
        if roblox_processes():
            break
        time.sleep(1)
    return LogWatcher(launched_at)


def main() -> None:
    ap = argparse.ArgumentParser(description="Reintră automat în Roblox după deconectare.")
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument("--place", type=int, help="Place ID-ul jocului (numărul din linkul jocului).")
    src.add_argument("--link", help="Link complet: roblox://... sau link de private server.")
    ap.add_argument("--private-code", help="linkCode pentru private server (cu --place).")
    ap.add_argument("--check", type=float, default=5, help="La câte secunde verifică (implicit 5).")
    ap.add_argument("--startup-wait", type=int, default=60, help="Cât așteaptă pornirea clientului (implicit 60s).")
    ap.add_argument("--rejoin-delay", type=int, default=10, help="Pauză înainte de reintrare (implicit 10s).")
    ap.add_argument("--freeze-timeout", type=int, default=0,
                    help="Repornește dacă logul nu se mai scrie N secunde (0 = oprit).")
    ap.add_argument("--webhook", help="Discord webhook opțional pentru notificări.")
    ap.add_argument("--no-initial-launch", action="store_true",
                    help="Nu porni Roblox la start dacă e deja deschis.")
    args = ap.parse_args()

    uri = build_uri(args)
    log(f"Link folosit: {uri}")
    log("Oprește cu Ctrl+C.")

    if args.no_initial_launch and roblox_processes():
        watcher = LogWatcher(time.time())
        watcher.path = newest_client_log(0)
        if watcher.path:
            watcher.pos = watcher.path.stat().st_size
    else:
        kill_roblox()
        watcher = launch(uri, args.startup_wait)

    rejoins = 0
    while True:
        time.sleep(args.check)
        reason = None

        if not roblox_processes():
            reason = "Roblox s-a închis"
        else:
            line = watcher.check()
            if line:
                reason = f"Deconectat ({line})"
            elif args.freeze_timeout:
                idle = watcher.seconds_since_write()
                if idle is not None and idle > args.freeze_timeout:
                    reason = f"Clientul pare blocat (fără activitate {int(idle)}s)"

        if reason is None:
            continue

        rejoins += 1
        log(f"{reason}. Reintru (#{rejoins}) în {args.rejoin_delay}s...")
        notify(args.webhook, f"Roblox: {reason}. Reintru (#{rejoins}).")
        kill_roblox()
        time.sleep(args.rejoin_delay)
        watcher = launch(uri, args.startup_wait)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        log("Oprit.")
