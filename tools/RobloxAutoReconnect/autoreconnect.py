"""
Roblox auto-reconnect.

Watches the Roblox client and puts you back into the game when:
  - your internet drops (it waits until the connection is back, then rejoins);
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
import socket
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


LOG_FILE: Path | None = None


def log(msg: str) -> None:
    line = f"[{datetime.now():%Y-%m-%d %H:%M:%S}] {msg}"
    print(line, flush=True)  # no-op when running hidden with pythonw
    if LOG_FILE:
        try:
            with LOG_FILE.open("a", encoding="utf-8") as f:
                f.write(line + "\n")
        except OSError:
            pass


def internet_ok() -> bool:
    """True if we can open a TCP connection to Roblox or a public DNS server."""
    for host in ("www.roblox.com", "1.1.1.1", "8.8.8.8"):
        try:
            socket.create_connection((host, 443), timeout=4).close()
            return True
        except OSError:
            continue
    return False


def internet_down() -> bool:
    """Two failed checks a few seconds apart, so a short blip does not kick you out."""
    if internet_ok():
        return False
    time.sleep(3)
    return not internet_ok()


def wait_for_internet(check: float) -> None:
    if internet_ok():
        return
    log("Nu ai internet. Aștept să revină conexiunea...")
    while not internet_ok():
        time.sleep(check)
    log("Internetul a revenit.")
    time.sleep(5)  # let the connection settle before launching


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


HERE = Path(__file__).resolve().parent
SETTINGS = HERE / "setari.txt"


def read_settings() -> dict[str, str]:
    """Reads KEY=value lines from setari.txt next to this script."""
    out: dict[str, str] = {}
    if SETTINGS.is_file():
        for raw in SETTINGS.read_text(encoding="utf-8-sig", errors="ignore").splitlines():
            line = raw.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                out[k.strip().upper()] = v.strip().strip('"')
    return out


def link_to_uri(link: str) -> str:
    """Turns a browser link into a roblox:// link that opens the client directly."""
    if link.startswith("roblox://") or link.startswith("roblox-player:"):
        return link
    u = urllib.parse.urlparse(link)
    q = urllib.parse.parse_qs(u.query)
    if u.path.rstrip("/").endswith("/share") and "code" in q:
        # New private-server share link: roblox.com/share?code=...&type=Server
        return "roblox://navigation/share_links?" + urllib.parse.urlencode(
            {"code": q["code"][0], "type": q.get("type", ["Server"])[0]})
    parts = [p for p in u.path.split("/") if p]
    if len(parts) >= 2 and parts[0] == "games" and parts[1].isdigit():
        params = {"placeId": parts[1]}
        if "privateServerLinkCode" in q:
            params["linkCode"] = q["privateServerLinkCode"][0]
        return "roblox://experiences/start?" + urllib.parse.urlencode(params)
    return link


def build_uri(place: int | None, private_code: str | None, link: str | None) -> str:
    if link:
        return link_to_uri(link)
    params = {"placeId": str(place)}
    if private_code:
        params["linkCode"] = private_code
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
    src = ap.add_mutually_exclusive_group()
    src.add_argument("--place", type=int, help="Place ID-ul jocului (numărul din linkul jocului).")
    src.add_argument("--link", help="Link complet: roblox://... sau link de private server.")
    ap.add_argument("--private-code", help="linkCode pentru private server (cu --place).")
    ap.add_argument("--check", type=float, default=5, help="La câte secunde verifică (implicit 5).")
    ap.add_argument("--startup-wait", type=int, default=60, help="Cât așteaptă pornirea clientului (implicit 60s).")
    ap.add_argument("--rejoin-delay", type=int, default=10, help="Pauză înainte de reintrare (implicit 10s).")
    ap.add_argument("--freeze-timeout", type=int, default=0,
                    help="Repornește dacă logul nu se mai scrie N secunde (0 = oprit).")
    ap.add_argument("--webhook", help="Discord webhook opțional pentru notificări.")
    ap.add_argument("--log-file", help="Scrie și într-un fișier (util când rulează ascuns).")
    ap.add_argument("--no-initial-launch", action="store_true",
                    help="Nu porni Roblox la start dacă e deja deschis.")
    args = ap.parse_args()

    global LOG_FILE
    if args.log_file:
        LOG_FILE = Path(args.log_file)

    cfg = read_settings()
    place, link = args.place, args.link
    if not place and not link:
        link = cfg.get("PRIVATE_LINK") or None
        pid = cfg.get("PLACE_ID", "")
        place = int(pid) if pid.isdigit() and pid != "1234567890" else None
        if not LOG_FILE:
            LOG_FILE = HERE / "autoreconnect.log"
        if cfg.get("FREEZE_TIMEOUT", "").isdigit() and not args.freeze_timeout:
            args.freeze_timeout = int(cfg["FREEZE_TIMEOUT"])
        args.webhook = args.webhook or cfg.get("WEBHOOK") or None
    if not place and not link:
        log(f"Lipsește jocul: pune PLACE_ID sau PRIVATE_LINK în {SETTINGS}")
        sys.exit(1)

    uri = build_uri(place, args.private_code, link)
    log(f"Link folosit: {uri}")
    log("Oprește cu Ctrl+C.")

    if args.no_initial_launch and roblox_processes():
        watcher = LogWatcher(time.time())
        watcher.path = newest_client_log(0)
        if watcher.path:
            watcher.pos = watcher.path.stat().st_size
    else:
        kill_roblox()
        wait_for_internet(args.check)
        watcher = launch(uri, args.startup_wait)

    rejoins = 0
    while True:
        time.sleep(args.check)
        reason = None

        if internet_down():
            reason = "Internetul a căzut"
        elif not roblox_processes():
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
        kill_roblox()
        time.sleep(args.rejoin_delay)
        wait_for_internet(args.check)
        notify(args.webhook, f"Roblox: am reintrat după: {reason}.")
        watcher = launch(uri, args.startup_wait)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        log("Oprit.")
    except Exception as e:  # keep a trace when running hidden
        log(f"Eroare neașteptată: {e!r}")
        raise
