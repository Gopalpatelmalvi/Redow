#!/usr/bin/env python3
"""Redow: get back your own deleted files from an Android phone over USB, or carve files out of a disk image.

Phone mode uses adb (Android Debug Bridge) and needs no root. It only reads the phone, except the optional
'put back on phone' step, which copies files you pick into a new folder on the phone and never overwrites.
Deep scan reads an image file you point to and saves what it finds to a folder you choose. The image is never written to.
Standard library only. The window needs tkinter, which the python.org Windows installer includes.
Picture previews of JPG and WEBP files need Pillow (pip install pillow); PNG and GIF work without it.

  python redow.py                              open the window
  python redow.py devices                      check the phone
  python redow.py scan --year 2026 [--by file|trash]
  python redow.py recover --year 2026 --out FOLDER (--all | --pick 1,3,5)
  python redow.py carve IMAGE_FILE FOLDER [--types jpg,png,pdf,mp4]
"""

import argparse
import datetime as dt
import hashlib
import os
import posixpath
import queue
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import threading
from dataclasses import dataclass
from typing import Callable, Optional

APP = "Redow"
CHUNK = 1 << 20
ADB_TIMEOUT = 60
POLL_TIMEOUT = 10
POLL_SECONDS = 2.0
SCAN_TIMEOUT = 900
PULL_TIMEOUT = 1800
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
RAW_PREFIX = "\\\\.\\"
PREVIEW_MAX_PX = 420
PREVIEW_MAX_BYTES = 30 << 20
PREVIEW_EXTS = {".jpg", ".jpeg", ".png", ".gif", ".webp"}
PHONE_ROOT = "/sdcard/"
DEFAULT_PHONE_DIR = "/sdcard/Pictures/Redow-Recovered/"
PILLOW_HINT = "Preview for JPG and WEBP needs Pillow. Open a command window and run: pip install pillow"
STATUS_COLORS = {"connected": "#1b7f3b", "disconnected": "#5f6368", "unauthorized": "#b26a00", "no_adb": "#b00020"}

PHONE_STEPS = (
    "1. On the phone, open Settings > About phone and tap 'Build number' 7 times. "
    "This turns on Developer options. (Menu names differ by phone brand.)\n"
    "2. Open Settings > System > Developer options and turn on 'USB debugging'.\n"
    "3. Plug the phone into this PC with a data USB cable (not a charge-only cable).\n"
    "4. On the phone, tap 'Allow' on the 'Allow USB debugging?' prompt. Tick 'Always allow from this computer'.\n"
    "5. Click 'Check phone' again. Keep the phone unlocked while Redow works."
)
ADB_HELP = (
    "adb (Android platform tools) was not found. Download 'platform-tools' for Windows from "
    "developer.android.com (SDK Platform-Tools), unzip it, and put the 'platform-tools' folder "
    "next to redow.py, so that platform-tools\\adb.exe exists. Then try again."
)
CARVE_WARNING = (
    "Deep scan reads an image file (a full copy of an SD card or disk) and saves the photos, videos "
    "and PDFs it finds by their file signature. The image file is never changed. Saved files have "
    "no original names (for example jpg_000001234567.jpg). Raw drives such as E: are not supported: "
    "make an image file of the card first. Big cards can take a long time."
)
RAW_MSG = "Raw drives such as E: are not supported. Make an image file of the card first, then pick that file."

# Places on the phone where deleted or hidden copies usually sit. Each entry: label, folder, depth, extra find tests.
SCAN_PLACES = (
    ("Phone trash", "/sdcard/", 6, ("-name", ".trashed-*")),
    ("Phone trash", "/sdcard/.Trash", 4, ()),
    ("Phone trash", "/sdcard/Android/.Trash", 4, ()),
    ("Gallery trash", "/sdcard/DCIM/.Trash", 3, ()),
    ("Gallery trash", "/sdcard/Pictures/.Trash", 3, ()),
    ("Thumbnails", "/sdcard/DCIM/.thumbnails", 3, ()),
    ("Thumbnails", "/sdcard/Pictures/.thumbnails", 3, ()),
    ("WhatsApp Sent", "/sdcard/WhatsApp/Media/WhatsApp Images/Sent", 2, ()),
    ("WhatsApp Sent", "/sdcard/WhatsApp/Media/WhatsApp Video/Sent", 2, ()),
    ("WhatsApp Private", "/sdcard/Android/media/com.whatsapp/WhatsApp/Media/WhatsApp Images/Private", 2, ()),
    ("WhatsApp Status", "/sdcard/WhatsApp/Media/.Statuses", 2, ()),
    ("WhatsApp Status", "/sdcard/Android/media/com.whatsapp/WhatsApp/Media/.Statuses", 2, ()),
    ("App cache", "/sdcard/Android/data", 5, ("-path", "*/cache/*")),
)

TRASH_RE = re.compile(r"^\.trashed-(\d{10}|\d{13})-(.+)$")
TYPE_EXTS = {
    "Photo": {".jpg", ".jpeg", ".png", ".heic", ".heif", ".gif", ".webp", ".bmp", ".dng"},
    "Video": {".mp4", ".3gp", ".mkv", ".mov", ".avi", ".webm", ".m4v"},
    "Audio": {".mp3", ".m4a", ".aac", ".ogg", ".opus", ".wav", ".amr"},
    "Document": {".pdf", ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx", ".txt", ".csv", ".odt"},
}


class AdbError(Exception):
    """A problem the member can fix. The message is shown as it is."""


# ---------- adb access ----------

def find_adb(script_dir=None):
    script_dir = script_dir or os.path.dirname(os.path.abspath(__file__))
    names = ["adb.exe", "adb"] if os.name == "nt" else ["adb"]
    for folder in (script_dir, os.path.join(script_dir, "platform-tools")):
        for name in names:
            candidate = os.path.join(folder, name)
            if os.path.isfile(candidate):
                return candidate
    return shutil.which("adb")


def run_adb(adb, args, serial=None, timeout=ADB_TIMEOUT):
    cmd = [adb]
    if serial:
        cmd += ["-s", serial]
    cmd += list(args)
    try:
        proc = subprocess.run(cmd, capture_output=True, timeout=timeout, creationflags=NO_WINDOW)
    except subprocess.TimeoutExpired:
        return 124, "", ""
    except OSError:
        return 127, "", ""
    return proc.returncode, proc.stdout.decode("utf-8", "replace").replace("\r\n", "\n"), proc.stderr.decode("utf-8", "replace")


def parse_devices(text):
    devices = []
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("*") or line.startswith("List of devices"):
            continue
        parts = line.split()
        if len(parts) >= 2:
            devices.append((parts[0], parts[1]))
    return devices


def list_devices(adb, runner=run_adb):
    if not adb:
        raise AdbError(ADB_HELP)
    rc, out, _ = runner(adb, ["devices"])
    if rc != 0:
        raise AdbError("The phone connection tool did not start. Close other phone manager programs and try again.")
    return parse_devices(out)


def phone_problem(devices):
    states = {state for _, state in devices}
    if "device" in states:
        return None
    if "unauthorized" in states:
        return "The phone is connected but not allowed yet. Unlock it and tap 'Allow' on the USB debugging prompt."
    if "offline" in states:
        return "The phone is connected but not responding. Unplug it, plug it in again and keep it unlocked."
    return "No phone found. Turn on USB debugging, use a data cable and choose 'File transfer' on the phone."


def connect(adb, runner=run_adb):
    devices = list_devices(adb, runner)
    problem = phone_problem(devices)
    if problem:
        raise AdbError(problem)
    return next(serial for serial, state in devices if state == "device")


# ---------- live connection status ----------

@dataclass(frozen=True)
class PhoneStatus:
    state: str  # "connected", "disconnected", "unauthorized" or "no_adb"
    serial: Optional[str] = None
    model: Optional[str] = None
    adb: Optional[str] = None


def adb_status(adb, runner=run_adb, models=None):
    """One reading of the phone connection. 'models' caches the model name per serial so it is asked once."""
    if not adb:
        return PhoneStatus("no_adb")
    rc, out, _ = runner(adb, ["devices"], timeout=POLL_TIMEOUT)
    if rc == 127:
        return PhoneStatus("no_adb")
    if rc != 0:
        return PhoneStatus("disconnected", adb=adb)
    devices = parse_devices(out)
    serial = next((s for s, state in devices if state == "device"), None)
    if serial is None:
        state = "unauthorized" if any(st == "unauthorized" for _, st in devices) else "disconnected"
        return PhoneStatus(state, adb=adb)
    model = models.get(serial) if models is not None else None
    if model is None:
        rc, out, _ = runner(adb, ["shell", "getprop", "ro.product.model"], serial=serial, timeout=POLL_TIMEOUT)
        model = out.strip() if rc == 0 and out.strip() else None
        if models is not None and model:
            models[serial] = model
    return PhoneStatus("connected", serial=serial, model=model, adb=adb)


def status_text(status):
    if status.state == "connected":
        return f"Connected: {status.model or status.serial}"
    if status.state == "unauthorized":
        return "Unauthorized: phone par USB debugging allow karo"
    if status.state == "no_adb":
        return "No adb found: put platform-tools next to redow.py"
    return "Disconnected: plug the phone in with a data cable"


class StatusPoller:
    """Calls get_status every few seconds in a background thread and reports only changes."""

    def __init__(self, get_status, on_change, interval=POLL_SECONDS):
        self.get_status, self.on_change, self.interval = get_status, on_change, interval
        self.last = None
        self.stop_flag = threading.Event()
        self.thread = None

    def poll_once(self):
        try:
            status = self.get_status()
        except Exception:
            return None
        if status != self.last:
            self.last = status
            self.on_change(status)
        return status

    def _run(self):
        while not self.stop_flag.is_set():
            self.poll_once()
            self.stop_flag.wait(self.interval)

    def start(self):
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()

    def stop(self):
        self.stop_flag.set()


# ---------- phone scan ----------

@dataclass
class Item:
    remote: str
    name: str
    size: int
    modified: dt.datetime
    trashed: Optional[dt.datetime]
    place: str
    kind: str
    date: Optional[dt.datetime] = None


@dataclass
class PullResult:
    item: Item
    local: str
    ok: bool
    note: str


def classify(name):
    ext = posixpath.splitext(name)[1].lower()
    for kind, exts in TYPE_EXTS.items():
        if ext in exts:
            return kind
    return "Other"


def parse_trash_name(base):
    """Return (trash time or None, original name) for a '.trashed-<stamp>-<name>' file."""
    m = TRASH_RE.match(base)
    if not m:
        return None, base
    stamp, original = m.group(1), m.group(2)
    try:
        seconds = int(stamp) / 1000 if len(stamp) == 13 else int(stamp)
        return dt.datetime.fromtimestamp(seconds), original
    except (OverflowError, OSError, ValueError):
        return None, original


def parse_stat_lines(text):
    rows = []
    for line in text.splitlines():
        parts = line.strip().split("|", 2)
        if len(parts) != 3 or not parts[0].isdigit() or not parts[1].isdigit():
            continue
        rows.append((posixpath.normpath(parts[2]), int(parts[0]), int(parts[1])))
    return rows


def make_item(path, mtime, size, place):
    trashed, name = parse_trash_name(posixpath.basename(path))
    try:
        modified = dt.datetime.fromtimestamp(mtime)
    except (OverflowError, OSError, ValueError):
        return None
    return Item(path, name, size, modified, trashed, place, classify(name))


def _scan_command(root, depth, extra):
    parts = ["find", shlex.quote(root), "-maxdepth", str(depth), "-type", "f"]
    parts += [shlex.quote(x) for x in extra]
    parts += ["-exec", "stat", "-c", shlex.quote("%Y|%s|%n"), shlex.quote("{}"), "+", "2>/dev/null"]
    return " ".join(parts)


def scan_phone(adb, serial, year, basis="file", runner=run_adb, progress=None):
    """Read-only search of the known places. basis 'file' uses the file's date; 'trash' uses the date in the trash name."""
    found = {}
    for label, root, depth, extra in SCAN_PLACES:
        if progress:
            progress(label)
        _, out, _ = runner(adb, ["shell", _scan_command(root, depth, extra)], serial=serial, timeout=SCAN_TIMEOUT)
        for path, mtime, size in parse_stat_lines(out):
            if path in found:
                continue
            item = make_item(path, mtime, size, label)
            if item is None:
                continue
            day = item.trashed if basis == "trash" else item.modified
            if day is None or day.year != year:
                continue
            item.date = day
            found[path] = item
    return sorted(found.values(), key=lambda it: it.date, reverse=True)


def safe_filename(name):
    clean = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name).strip().rstrip(". ")
    if not clean:
        return "file"
    reserved = {"CON", "PRN", "AUX", "NUL"} | {f"{p}{i}" for p in ("COM", "LPT") for i in range(1, 10)}
    if clean.split(".")[0].upper() in reserved:
        clean = "_" + clean
    return clean


def unique_path(folder, name):
    stem, ext = os.path.splitext(name)
    candidate = os.path.join(folder, name)
    n = 2
    while os.path.exists(candidate):
        candidate = os.path.join(folder, f"{stem} ({n}){ext}")
        n += 1
    return candidate


def pull_items(adb, serial, items, dest_dir, runner=run_adb, progress=None):
    """Copy files off the phone with adb pull. Nothing is deleted on the phone."""
    os.makedirs(dest_dir, exist_ok=True)
    results = []
    for item in items:
        local = unique_path(dest_dir, safe_filename(item.name))
        if progress:
            progress(f"Copying {item.name} ...")
        rc, _, _ = runner(adb, ["pull", item.remote, local], serial=serial, timeout=PULL_TIMEOUT)
        got = os.path.getsize(local) if os.path.isfile(local) else -1
        if got == item.size and rc == 0:
            ok, note = True, "copied and size checked"
        elif got < 0:
            ok, note = False, "could not copy (the file may have moved or been removed on the phone)"
        elif got == item.size:
            ok, note = False, "copied, but the phone tool reported a problem; please check the file"
        else:
            ok, note = False, f"size differs ({got} of {item.size} bytes); the copy may be incomplete"
        results.append(PullResult(item, local, ok, note))
        if progress:
            progress(f"  {'OK' if ok else 'Problem'}: {item.name} - {note}")
    return results


# ---------- picture preview ----------

def preview_supported(name):
    return posixpath.splitext(name)[1].lower() in PREVIEW_EXTS


def fetch_preview(adb, serial, item, cache_dir, runner=run_adb):
    """Copy one picture from the phone into a cache folder, for preview only. Returns the cache path."""
    if item.size > PREVIEW_MAX_BYTES:
        raise AdbError("This picture is too big to preview. Recover it and open it on the PC instead.")
    ext = posixpath.splitext(item.name)[1].lower()
    os.makedirs(cache_dir, exist_ok=True)
    key = hashlib.sha1(item.remote.encode("utf-8", "replace")).hexdigest()[:16]
    local = os.path.join(cache_dir, key + ext)
    if os.path.isfile(local) and os.path.getsize(local) == item.size:
        return local
    rc, _, _ = runner(adb, ["pull", item.remote, local], serial=serial, timeout=PULL_TIMEOUT)
    got = os.path.getsize(local) if os.path.isfile(local) else -1
    if rc != 0 or got != item.size:
        raise AdbError("Could not load this picture from the phone for a preview. It may have been moved or removed.")
    return local


def open_folder(path, opener=None):
    """Create the folder if needed and open it in the file manager."""
    os.makedirs(path, exist_ok=True)
    if opener:
        opener(path)
    elif os.name == "nt":
        os.startfile(path)  # noqa: B606 - opens a folder the member chose
    elif sys.platform == "darwin":
        subprocess.Popen(["open", path])
    else:
        subprocess.Popen(["xdg-open", path])


# ---------- put files back on the phone ----------

@dataclass
class RestoreResult:
    local: str
    remote: str
    ok: bool
    note: str


def validate_phone_dir(path):
    clean = posixpath.normpath((path or "").strip())
    if not clean.startswith(PHONE_ROOT) or len(clean) <= len(PHONE_ROOT) or any(ord(c) < 32 for c in clean):
        raise ValueError("The phone folder must start with /sdcard/ (for example /sdcard/Pictures/Redow-Recovered/).")
    return clean


def _shell_line(*parts):
    return " ".join(shlex.quote(p) for p in parts)


def _phone_names(adb, serial, folder, runner):
    rc, out, _ = runner(adb, ["shell", _shell_line("ls", "-1", folder)], serial=serial, timeout=ADB_TIMEOUT)
    if rc != 0:
        return set()
    return {line.strip() for line in out.splitlines() if line.strip()}


def _remote_size(adb, serial, remote, runner):
    _, out, _ = runner(adb, ["shell", _shell_line("stat", "-c", "%s", remote)], serial=serial, timeout=ADB_TIMEOUT)
    text = out.strip()
    return int(text) if text.isdigit() else None


def _unique_remote(folder, name, taken):
    stem, ext = posixpath.splitext(name)
    candidate, n = name, 2
    while candidate in taken:
        candidate = f"{stem} ({n}){ext}"
        n += 1
    taken.add(candidate)
    return posixpath.join(folder, candidate)


def _media_scan(adb, serial, remote, runner):
    """Ask the phone's media scanner to index the file, so the gallery can show it."""
    command = "am broadcast -a android.intent.action.MEDIA_SCANNER_SCAN_FILE -d " + shlex.quote("file://" + remote)
    runner(adb, ["shell", command], serial=serial, timeout=ADB_TIMEOUT)


def restore_to_phone(adb, serial, local_paths, phone_dir, runner=run_adb, progress=None):
    """Copy PC files into a phone folder. Existing names are never overwritten; the size is checked on the phone."""
    folder = validate_phone_dir(phone_dir)
    runner(adb, ["shell", _shell_line("mkdir", "-p", folder)], serial=serial, timeout=ADB_TIMEOUT)
    taken = _phone_names(adb, serial, folder, runner)
    results = []
    for local in local_paths:
        name = safe_filename(os.path.basename(local))
        remote = _unique_remote(folder, name, taken)
        if not os.path.isfile(local):
            results.append(RestoreResult(local, remote, False, "file not found on this PC"))
            continue
        size = os.path.getsize(local)
        if progress:
            progress(f"Putting back {name} ...")
        rc, _, _ = runner(adb, ["push", local, remote], serial=serial, timeout=PULL_TIMEOUT)
        if rc != 0:
            results.append(RestoreResult(local, remote, False, "the phone did not accept the file"))
            continue
        got = _remote_size(adb, serial, remote, runner)
        _media_scan(adb, serial, remote, runner)
        if got == size:
            ok, note = True, f"on the phone as {posixpath.basename(remote)}, size checked"
        elif got is None:
            ok, note = False, "copied, but the size on the phone could not be checked; look for it in the gallery"
        else:
            ok, note = False, f"size on the phone differs ({got} of {size} bytes); the copy may be incomplete"
        results.append(RestoreResult(local, remote, ok, note))
        if progress:
            progress(f"  {'OK' if ok else 'Problem'}: {name} - {note}")
    return results


# ---------- deep scan (file carving) ----------

class Cancelled(Exception):
    pass


@dataclass(frozen=True)
class Signature:
    ext: str
    header: bytes
    adjust: int
    valid: Callable
    max_size: int
    min_size: int
    finder: Callable


@dataclass
class CarveResult:
    counts: dict
    unverified: int
    skipped: int
    out_dir: str
    cancelled: bool


def _find_next(f, start, headers, limit, check=None):
    """Earliest (position, kind) of any header that starts before limit, or None."""
    overlap = max(len(h) for h, _ in headers) - 1
    carry, read_pos = b"", start
    f.seek(start)
    while read_pos < limit:
        if check and check(read_pos):
            raise Cancelled()
        data = f.read(CHUNK)
        if not data:
            return None
        buf = carry + data
        buf_start = read_pos - len(carry)
        read_pos += len(data)
        best = None
        for header, kind in headers:
            i = buf.find(header)
            if i != -1 and (best is None or i < best[0]):
                best = (i, kind)
        if best is not None:
            pos = buf_start + best[0]
            return (pos, best[1]) if pos < limit else None
        carry = buf[-overlap:] if overlap else b""
    return None


def _find_marker(f, start, stop, marker, last, check=None):
    """Offset of the first (or last) marker that ends before stop, or None."""
    keep = len(marker) - 1
    carry, read_pos, found = b"", start, None
    f.seek(start)
    while read_pos < stop:
        if check and check(read_pos):
            raise Cancelled()
        data = f.read(min(CHUNK, stop - read_pos))
        if not data:
            break
        buf = carry + data
        buf_start = read_pos - len(carry)
        read_pos += len(data)
        i = buf.find(marker)
        while i != -1:
            found = buf_start + i
            if not last:
                return found
            i = buf.find(marker, i + 1)
        carry = buf[-keep:] if keep else b""
    return found


def _next_start(f, start, limit, headers, check=None):
    hit = _find_next(f, start + 8, headers, limit, check)
    return limit if hit is None else hit[0] + SIGNATURES[hit[1]].adjust


def _valid_jpg(head):
    return len(head) >= 4 and head[:3] == b"\xff\xd8\xff" and head[3] in {0xC0, 0xC2, 0xC4, 0xDB, 0xE0, 0xE1, 0xE2, 0xE3, 0xE8, 0xEE, 0xFE}


def _valid_png(head):
    return head.startswith(b"\x89PNG\r\n\x1a\n")


def _valid_pdf(head):
    return head.startswith(b"%PDF-") and len(head) >= 8 and head[5:6].isdigit()


MP4_BRANDS = {b"isom", b"iso2", b"iso3", b"iso4", b"iso5", b"iso6", b"mp41", b"mp42", b"avc1", b"M4V ", b"M4A ", b"qt  ", b"3gp4", b"3gp5", b"3gp6", b"3gg6", b"dash", b"msdh"}


def _valid_mp4(head):
    return len(head) >= 12 and head[4:8] == b"ftyp" and head[8:12] in MP4_BRANDS and int.from_bytes(head[0:4], "big") >= 8


def _end_jpeg(f, start, limit, headers, check):
    """Walk the JPEG segments (so an embedded thumbnail is skipped), then take the first end marker after the image data."""
    pos = start + 2
    while pos + 4 <= limit:
        f.seek(pos)
        b = f.read(4)
        if len(b) < 4 or b[0] != 0xFF:
            return None, False
        m = b[1]
        if m == 0xFF:
            pos += 1
            continue
        if m == 0xD9:
            return pos + 2, True
        if m == 0xD8 or m == 0x01 or 0xD0 <= m <= 0xD7:
            pos += 2
            continue
        seg = int.from_bytes(b[2:4], "big")
        if seg < 2:
            return None, False
        pos += 2 + seg
        if m == 0xDA:
            hit = _find_marker(f, pos, limit, b"\xff\xd9", False, check)
            return (hit + 2, True) if hit is not None else (None, False)
    return None, False


def _end_png(f, start, limit, headers, check):
    hit = _find_marker(f, start, limit, b"IEND\xaeB`\x82", False, check)
    return (hit + 8, True) if hit is not None else (None, False)


def _end_pdf(f, start, limit, headers, check):
    stop = _next_start(f, start, limit, [(b"%PDF-", "pdf")], check)
    hit = _find_marker(f, start, stop, b"%%EOF", True, check)
    if hit is None:
        return None, False
    end = hit + 5
    f.seek(end)
    for byte in f.read(2):
        if byte not in (10, 13):
            break
        end += 1
    return end, True


def _end_mp4(f, start, limit, headers, check):
    """Walk the top-level boxes. Complete when the last box read is 'moov' (the index); otherwise a cut-off guess."""
    pos, last_kind, last_end = start, None, None
    while pos + 8 <= limit:
        f.seek(pos)
        head = f.read(16)
        size = int.from_bytes(head[:4], "big")
        kind = head[4:8]
        if not all(0x20 <= c < 0x7F for c in kind):
            break
        if size == 1:
            if len(head) < 16:
                break
            size = int.from_bytes(head[8:16], "big")
        if size < 8:
            break
        pos += size
        if pos > limit:
            last_end = limit
            break
        last_kind, last_end = kind, pos
    if last_end is None:
        return None, False
    return last_end, last_kind == b"moov"


SIGNATURES = {
    "jpg": Signature("jpg", b"\xff\xd8\xff", 0, _valid_jpg, 30 << 20, 4096, _end_jpeg),
    "png": Signature("png", b"\x89PNG\r\n\x1a\n", 0, _valid_png, 30 << 20, 1024, _end_png),
    "pdf": Signature("pdf", b"%PDF-", 0, _valid_pdf, 200 << 20, 2048, _end_pdf),
    "mp4": Signature("mp4", b"ftyp", -4, _valid_mp4, 300 << 20, 65536, _end_mp4),
}


def _write_range(f, start, end, path):
    f.seek(start)
    remaining = end - start
    with open(path, "xb") as out:
        while remaining > 0:
            data = f.read(min(CHUNK, remaining))
            if not data:
                break
            out.write(data)
            remaining -= len(data)


def carve(source, out_dir, kinds=None, check=None):
    """Read-only signature carving. check(position) returns True to stop early. Output names include the byte offset."""
    kinds = list(kinds) if kinds else list(SIGNATURES)
    bad = [k for k in kinds if k not in SIGNATURES]
    if bad:
        raise ValueError("Unknown file type: " + ", ".join(bad))
    if source.startswith(RAW_PREFIX):
        raise ValueError(RAW_MSG)
    if not os.path.isfile(source):
        raise FileNotFoundError("Image file not found.")
    os.makedirs(out_dir, exist_ok=True)
    headers = [(SIGNATURES[k].header, k) for k in kinds]
    total = os.path.getsize(source)
    src_real = os.path.realpath(source)
    result = CarveResult({k: 0 for k in kinds}, 0, 0, out_dir, False)
    pos = 0
    try:
        with open(source, "rb") as f:
            while pos < total:
                hit = _find_next(f, pos, headers, total, check)
                if hit is None:
                    break
                header_pos, kind = hit
                sig = SIGNATURES[kind]
                start = header_pos + sig.adjust
                pos = header_pos + 1
                if start < 0:
                    continue
                f.seek(start)
                if not sig.valid(f.read(16)):
                    continue
                end, verified = sig.finder(f, start, min(total, start + sig.max_size), headers, check)
                if end is None or end - start < sig.min_size:
                    result.skipped += 1
                    continue
                out_path = os.path.join(out_dir, f"{kind}_{start:012d}.{sig.ext}")
                if os.path.realpath(out_path) == src_real:
                    raise ValueError("The output would overwrite the image file. Choose another folder.")
                if not os.path.exists(out_path):
                    _write_range(f, start, end, out_path)
                result.counts[kind] += 1
                if not verified:
                    result.unverified += 1
                pos = end
    except Cancelled:
        result.cancelled = True
    return result


# ---------- helpers and command line ----------

def human_size(n):
    for unit in ("B", "KB", "MB"):
        if n < 1024:
            return f"{n} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} GB"


def default_folder(name):
    return os.path.join(os.path.expanduser("~"), name)


def print_items(items):
    if not items:
        print("Nothing found for that year in the places Redow checks.")
    for i, it in enumerate(items, 1):
        print(f"{i:>4}  {it.name[:48]:<48} {it.kind:<8} {human_size(it.size):>9}  {it.date:%Y-%m-%d %H:%M}  {it.place}")


def run_gui():
    try:
        import tkinter as tk
        from tkinter import filedialog, messagebox, ttk
        from tkinter.scrolledtext import ScrolledText
    except ImportError:
        print("This Python has no window support (tkinter). Use the command mode: python redow.py --help", file=sys.stderr)
        return 1
    root = tk.Tk()
    App(root, tk, ttk, filedialog, messagebox, ScrolledText)
    root.mainloop()
    return 0


class App:
    def __init__(self, root, tk, ttk, filedialog, messagebox, scrolled_text, poll=True):
        self.root, self.tk, self.ttk = root, tk, ttk
        self.filedialog, self.messagebox = filedialog, messagebox
        self.adb = find_adb()
        self.status = None
        self.models = {}
        self.items = []
        self.checked = set()
        self.local_by_remote = {}
        self.events = queue.Queue()
        self.busy = False
        self.stop_flag = threading.Event()
        self.cache_dir = tempfile.mkdtemp(prefix="redow-preview-")
        self.preview_token = 0
        self.preview_photo = None
        self.year_var = tk.StringVar(value=str(dt.date.today().year))
        self.basis_var = tk.StringVar(value="file")
        self.status_var = tk.StringVar(value="")
        self.badge_var = tk.StringVar(value="Checking phone ...")
        self.out_var = tk.StringVar(value=default_folder("Redow_recovered"))
        self.phone_dir_var = tk.StringVar(value=DEFAULT_PHONE_DIR)
        self.img_var = tk.StringVar()
        self.carve_out_var = tk.StringVar(value=default_folder("Redow_carved"))
        self.kind_vars = {k: tk.BooleanVar(value=True) for k in SIGNATURES}
        self._build(scrolled_text)
        self.root.protocol("WM_DELETE_WINDOW", self.on_close)
        if self.adb is None:
            self.log(ADB_HELP)
        self.poller = StatusPoller(lambda: adb_status(find_adb(), models=self.models), self._status_from_thread)
        if poll:
            self.poller.start()
        self.root.after(100, self._pump)

    def _build(self, scrolled_text):
        tk, ttk = self.tk, self.ttk
        self.root.title(APP)
        nb = ttk.Notebook(self.root)
        nb.pack(fill="both", expand=True, padx=8, pady=8)
        phone = ttk.Frame(nb, padding=8)
        carve_tab = ttk.Frame(nb, padding=8)
        nb.add(phone, text="Phone recovery")
        nb.add(carve_tab, text="Deep scan (image file)")

        top = ttk.Frame(phone)
        top.pack(fill="x")
        self.badge = tk.Label(top, textvariable=self.badge_var, fg="white", bg=STATUS_COLORS["disconnected"], padx=8, pady=3, anchor="w")
        self.badge.pack(side="left")
        ttk.Button(top, text="1. Check phone", command=self.on_check).pack(side="left", padx=8)
        ttk.Label(top, textvariable=self.status_var).pack(side="left", padx=8)

        opts = ttk.Frame(phone)
        opts.pack(fill="x", pady=6)
        ttk.Label(opts, text="Year:").pack(side="left")
        ttk.Spinbox(opts, from_=2000, to=2100, width=6, textvariable=self.year_var).pack(side="left", padx=4)
        ttk.Radiobutton(opts, text="File date", variable=self.basis_var, value="file").pack(side="left", padx=4)
        ttk.Radiobutton(opts, text="Trash date (trashed files only)", variable=self.basis_var, value="trash").pack(side="left", padx=4)
        self.scan_btn = ttk.Button(opts, text="2. Scan phone", command=self.on_scan)
        self.scan_btn.pack(side="left", padx=8)
        self.scan_btn.state(["disabled"])

        body = ttk.Frame(phone)
        body.pack(fill="both", expand=True)
        left = ttk.Frame(body)
        left.pack(side="left", fill="both", expand=True)
        right = ttk.Frame(body, width=340)
        right.pack_propagate(False)
        right.pack(side="right", fill="y", padx=(8, 0))

        cols = ("pick", "name", "type", "size", "date", "place")
        heads = {"pick": "Pick", "name": "Name", "type": "Type", "size": "Size", "date": "Date", "place": "Found in"}
        widths = {"pick": 50, "name": 200, "type": 80, "size": 80, "date": 130, "place": 160}
        self.tree = ttk.Treeview(left, columns=cols, show="headings", height=12, selectmode="browse")
        for c in cols:
            self.tree.heading(c, text=heads[c])
            self.tree.column(c, width=widths[c], stretch=(c == "name"))
        self.tree.pack(fill="both", expand=True)
        self.tree.bind("<Button-1>", self.on_tree_click)
        self.tree.bind("<<TreeviewSelect>>", self.on_select)

        ttk.Label(right, text="Preview").pack(anchor="w")
        self.preview_box = tk.Label(right, text="Select a picture to see it here.", bg="#f1f1f1", wraplength=320, justify="center")
        self.preview_box.pack(fill="both", expand=True)
        self.preview_caption = ttk.Label(right, text="", wraplength=320, justify="left")
        self.preview_caption.pack(anchor="w", pady=(4, 0))

        bottom = ttk.Frame(phone)
        bottom.pack(fill="x", pady=6)
        ttk.Button(bottom, text="Select all", command=self.select_all).pack(side="left")
        ttk.Button(bottom, text="Clear", command=self.select_none).pack(side="left", padx=4)
        ttk.Label(bottom, text="Save to:").pack(side="left", padx=(12, 4))
        ttk.Entry(bottom, textvariable=self.out_var, width=36).pack(side="left")
        ttk.Button(bottom, text="Browse", command=lambda: self.browse(self.out_var)).pack(side="left", padx=4)
        ttk.Button(bottom, text="Open folder", command=lambda: self.open_var(self.out_var)).pack(side="left", padx=4)
        self.recover_btn = ttk.Button(bottom, text="3. Recover checked files", command=self.on_recover)
        self.recover_btn.pack(side="left", padx=8)
        self.recover_btn.state(["disabled"])

        restore = ttk.Frame(phone)
        restore.pack(fill="x", pady=(0, 6))
        ttk.Label(restore, text="Put back on phone, into folder:").pack(side="left")
        ttk.Entry(restore, textvariable=self.phone_dir_var, width=40).pack(side="left", padx=4)
        self.restore_btn = ttk.Button(restore, text="Phone me wapas daalo", command=self.on_restore)
        self.restore_btn.pack(side="left", padx=8)
        self.restore_btn.state(["disabled"])
        ttk.Label(restore, text="Pick files from this PC; they are copied to the phone. Same-name files are kept, not replaced.").pack(side="left")

        ttk.Label(carve_tab, text=CARVE_WARNING, wraplength=760, justify="left").pack(anchor="w")
        r1 = ttk.Frame(carve_tab)
        r1.pack(fill="x", pady=6)
        ttk.Label(r1, text="Image file:").pack(side="left")
        ttk.Entry(r1, textvariable=self.img_var, width=52).pack(side="left", padx=4)
        ttk.Button(r1, text="Browse", command=self.browse_image).pack(side="left")
        r2 = ttk.Frame(carve_tab)
        r2.pack(fill="x", pady=6)
        ttk.Label(r2, text="Save to:").pack(side="left")
        ttk.Entry(r2, textvariable=self.carve_out_var, width=52).pack(side="left", padx=4)
        ttk.Button(r2, text="Browse", command=lambda: self.browse(self.carve_out_var)).pack(side="left")
        ttk.Button(r2, text="Open folder", command=lambda: self.open_var(self.carve_out_var)).pack(side="left", padx=4)
        r3 = ttk.Frame(carve_tab)
        r3.pack(fill="x", pady=6)
        ttk.Label(r3, text="Types:").pack(side="left")
        for k, var in self.kind_vars.items():
            ttk.Checkbutton(r3, text=k.upper(), variable=var).pack(side="left", padx=4)
        ttk.Button(r3, text="Start deep scan", command=self.on_carve).pack(side="left", padx=8)
        ttk.Button(r3, text="Stop", command=self.on_stop).pack(side="left")

        self.logbox = scrolled_text(self.root, height=10, state="disabled")
        self.logbox.pack(fill="both", expand=False, padx=8, pady=(0, 8))

    def log(self, text):
        self.logbox.configure(state="normal")
        self.logbox.insert("end", text + "\n")
        self.logbox.see("end")
        self.logbox.configure(state="disabled")

    def post(self, fn):
        self.events.put(fn)

    def _progress(self, msg):
        self.post(lambda m=msg: self.log(m))

    def _status_from_thread(self, status):
        self.post(lambda s=status: self._on_status(s))

    def _pump(self):
        while True:
            try:
                fn = self.events.get_nowait()
            except queue.Empty:
                break
            try:
                fn()
            except Exception:
                self.log("Internal error while updating the window.")
        self.root.after(100, self._pump)

    def _on_status(self, status):
        previous = self.status
        self.status = status
        if status.adb:
            self.adb = status.adb
        text = status_text(status)
        self.badge_var.set(text)
        self.badge.configure(bg=STATUS_COLORS[status.state])
        connected = status.state == "connected"
        for btn in (self.scan_btn, self.recover_btn, self.restore_btn):
            btn.state(["!disabled"] if connected else ["disabled"])
        if previous is None or previous.state != status.state or previous.serial != status.serial:
            self.log(text)

    def on_close(self):
        self.poller.stop()
        shutil.rmtree(self.cache_dir, ignore_errors=True)
        self.root.destroy()

    def _idle(self):
        self.busy = False

    def _background(self, work, done):
        if self.busy:
            self.log("Please wait. The last task is still running.")
            return
        self.busy = True

        def run():
            try:
                result = work()
            except (AdbError, ValueError, FileNotFoundError) as exc:
                msg = str(exc)
                self.post(lambda m=msg: self.log(m))
            except Exception as exc:
                msg = f"Something went wrong ({type(exc).__name__}). Check the phone or the file and try again."
                self.post(lambda m=msg: self.log(m))
            else:
                self.post(lambda r=result: done(r))
            finally:
                self.post(self._idle)

        threading.Thread(target=run, daemon=True).start()

    def _year(self):
        try:
            year = int(self.year_var.get())
        except ValueError:
            year = 0
        if not 2000 <= year <= 2100:
            self.log("Type a year between 2000 and 2100.")
            return None
        return year

    def browse(self, var):
        folder = self.filedialog.askdirectory(initialdir=var.get() or os.path.expanduser("~"))
        if folder:
            var.set(folder)

    def browse_image(self):
        path = self.filedialog.askopenfilename(filetypes=[("Disk or card image", "*.img *.dd *.bin *.raw *.iso"), ("All files", "*.*")])
        if path:
            self.img_var.set(path)

    def open_var(self, var):
        folder = var.get().strip()
        if not folder:
            self.log("Choose a folder first.")
            return
        try:
            open_folder(folder)
        except OSError:
            self.log(f"Could not open that folder. Open it by hand: {folder}")

    def on_check(self):
        def work():
            return list_devices(self.adb)

        def done(devices):
            problem = phone_problem(devices)
            if problem:
                self.status_var.set("Phone not ready.")
                self.log(problem)
                self.messagebox.showinfo(APP, PHONE_STEPS)
            else:
                self.status_var.set("Phone ready.")
                self.log("Phone is connected and allowed. Now click 2. Scan phone.")

        self._background(work, done)

    def on_scan(self):
        year = self._year()
        if year is None:
            return
        basis = self.basis_var.get()

        def work():
            serial = connect(self.adb)
            self.post(lambda: self.status_var.set("Phone ready. Scanning..."))
            return scan_phone(self.adb, serial, year, basis, progress=self._progress)

        def done(items):
            self.items = items
            self.checked = set()
            self.tree.delete(*self.tree.get_children())
            for i, it in enumerate(items):
                self.tree.insert("", "end", iid=str(i), values=("[ ]", it.name, it.kind, human_size(it.size), f"{it.date:%Y-%m-%d %H:%M}", it.place))
            self.status_var.set("Phone ready.")
            self.log(f"Found {len(items)} file(s) for {year}. Click the Pick column to tick the ones you want.")

        self._background(work, done)

    def on_tree_click(self, event):
        if self.tree.identify_region(event.x, event.y) != "cell" or self.tree.identify_column(event.x) != "#1":
            return
        row = self.tree.identify_row(event.y)
        if not row:
            return
        idx = int(row)
        if idx in self.checked:
            self.checked.discard(idx)
        else:
            self.checked.add(idx)
        self.tree.set(row, "pick", "[x]" if idx in self.checked else "[ ]")

    def _set_checks(self, indexes):
        self.checked = set(indexes)
        for iid in self.tree.get_children():
            self.tree.set(iid, "pick", "[x]" if int(iid) in self.checked else "[ ]")

    def select_all(self):
        self._set_checks(range(len(self.items)))

    def select_none(self):
        self._set_checks([])

    def on_select(self, event=None):
        sel = self.tree.selection()
        if not sel:
            return
        item = self.items[int(sel[0])]
        self.preview_token += 1
        token = self.preview_token
        self.preview_caption.configure(text=f"{item.name}\n{human_size(item.size)}  {item.date:%Y-%m-%d %H:%M}  {item.place}")
        if not preview_supported(item.name):
            self._set_preview_text("No preview for this type of file.", token)
            return
        local = self.local_by_remote.get(item.remote)
        if local and os.path.isfile(local):
            self._show_preview_file(local, token)
            return
        status = self.status
        if not status or status.state != "connected":
            self._set_preview_text("Connect the phone to preview this file. It is still on the phone.", token)
            return
        self._set_preview_text("Loading preview ...", token)
        adb, serial, cache = self.adb, status.serial, self.cache_dir

        def run():
            try:
                path = fetch_preview(adb, serial, item, cache)
            except AdbError as exc:
                msg = str(exc)
                self.post(lambda: self._set_preview_text(msg, token))
            except Exception:
                self.post(lambda: self._set_preview_text("Preview not available for this file.", token))
            else:
                self.post(lambda: self._show_preview_file(path, token))

        threading.Thread(target=run, daemon=True).start()

    def _set_preview_text(self, text, token=None):
        if token is not None and token != self.preview_token:
            return
        self.preview_photo = None
        self.preview_box.configure(image="", text=text)

    def _show_preview_file(self, path, token):
        if token != self.preview_token:
            return
        photo, problem = self._make_photo(path, os.path.splitext(path)[1].lower())
        if photo is None:
            self._set_preview_text(problem, token)
            return
        self.preview_photo = photo
        self.preview_box.configure(image=photo, text="")

    def _make_photo(self, path, ext):
        """Returns (image, None) or (None, message). Pillow handles every type; without it only PNG and GIF show."""
        try:
            from PIL import Image, ImageTk
        except ImportError:
            Image = ImageTk = None
        try:
            if Image is not None:
                img = Image.open(path)
                img.thumbnail((PREVIEW_MAX_PX, PREVIEW_MAX_PX))
                return ImageTk.PhotoImage(img), None
            if ext in (".png", ".gif"):
                img = self.tk.PhotoImage(file=path)
                factor = max(1, -(-max(img.width(), img.height()) // PREVIEW_MAX_PX))
                return (img.subsample(factor) if factor > 1 else img), None
        except Exception:
            return None, "This picture could not be shown. The file may be damaged."
        return None, PILLOW_HINT

    def on_recover(self):
        if not self.items:
            self.log("Scan the phone first (step 2).")
            return
        picked = [self.items[i] for i in sorted(self.checked)]
        if not picked:
            self.log("Tick at least one file: click the Pick column.")
            return
        out = self.out_var.get().strip()
        if not out:
            self.log("Choose a folder to save to.")
            return

        def work():
            serial = connect(self.adb)
            return pull_items(self.adb, serial, picked, out, progress=self._progress)

        def done(results):
            good = [r for r in results if r.ok]
            for r in results:
                if os.path.isfile(r.local):
                    self.local_by_remote[r.item.remote] = r.local
            self.log(f"Copied {len(good)} of {len(results)} file(s) to: {os.path.abspath(out)}")
            for r in results:
                if not r.ok:
                    self.log(f"Not fully copied: {r.item.name} - {r.note}")
            self.log("Trashed files were restored to their original names where the name was readable.")

        self._background(work, done)

    def on_restore(self):
        status = self.status
        if not status or status.state != "connected":
            self.log("Connect the phone first (USB debugging on, and 'Allow' tapped on the phone).")
            return
        try:
            phone_dir = validate_phone_dir(self.phone_dir_var.get())
        except ValueError as exc:
            self.log(str(exc))
            return
        paths = self.filedialog.askopenfilenames(
            title="Pick recovered files to put back on the phone",
            initialdir=self.out_var.get().strip() or default_folder("Redow_recovered"),
            filetypes=[("Pictures and videos", "*.jpg *.jpeg *.png *.gif *.webp *.mp4 *.3gp"), ("All files", "*.*")],
        )
        if isinstance(paths, str):
            paths = self.root.tk.splitlist(paths)
        paths = list(paths or [])
        if not paths:
            return
        if not self.messagebox.askyesno(APP, f"Copy {len(paths)} file(s) to {phone_dir} on the phone?\nFiles with the same name already there are kept; the copy gets a new name."):
            return
        adb, serial = self.adb, status.serial
        self.log(f"Putting {len(paths)} file(s) back on the phone ...")

        def work():
            return restore_to_phone(adb, serial, paths, phone_dir, progress=self._progress)

        def done(results):
            good = [r for r in results if r.ok]
            self.log(f"Put back and checked {len(good)} of {len(results)} file(s) in {phone_dir} on the phone.")
            for r in results:
                if not r.ok:
                    self.log(f"Not put back: {os.path.basename(r.local)} - {r.note}")
            self.log("A gallery scan was asked for each file. The gallery can take a minute to show them.")

        self._background(work, done)

    def on_carve(self):
        src = self.img_var.get().strip()
        out = self.carve_out_var.get().strip()
        kinds = [k for k, v in self.kind_vars.items() if v.get()]
        if src.startswith(RAW_PREFIX):
            self.log(RAW_MSG)
            return
        if not src or not os.path.isfile(src):
            self.log("Pick an image file first.")
            return
        if not kinds or not out:
            self.log("Tick at least one file type and choose a folder to save to.")
            return
        self.stop_flag.clear()
        total = max(os.path.getsize(src), 1)
        step = 256 << 20
        last = [0]

        def check(pos):
            if pos - last[0] >= step:
                last[0] = pos
                self._progress(f"Scanned about {100 * pos // total}% of the image ...")
            return self.stop_flag.is_set()

        def done(res):
            summary = ", ".join(f"{k.upper()} {n}" for k, n in res.counts.items())
            self.log(("Stopped early. " if res.cancelled else "Deep scan finished. ") + f"Found: {summary}.")
            if res.unverified:
                self.log(f"{res.unverified} video file(s) may be cut short or not play; the end could not be checked.")
            self.log(f"Files are in: {res.out_dir}. They have no original names.")

        self.log("Deep scan started. This can take a long time on big cards.")
        self._background(lambda: carve(src, out, kinds, check=check), done)

    def on_stop(self):
        self.stop_flag.set()
        self.log("Stopping after the current step ...")


# ---------- command line ----------

def cmd_devices(adb):
    devices = list_devices(adb)
    problem = phone_problem(devices)
    if problem:
        print(problem)
        print(PHONE_STEPS)
        return 1
    print("Phone is connected and allowed.")
    return 0


def cmd_scan(adb, args):
    serial = connect(adb)
    items = scan_phone(adb, serial, args.year, args.by, progress=lambda label: print(f"Looking in: {label}", file=sys.stderr))
    print_items(items)
    return 0


def cmd_recover(adb, args):
    serial = connect(adb)
    items = scan_phone(adb, serial, args.year, args.by)
    if args.all:
        picked = items
    else:
        try:
            numbers = [int(x) for x in args.pick.split(",") if x.strip()]
        except ValueError:
            print("Use numbers separated by commas, for example --pick 1,3,5")
            return 2
        if not numbers or any(n < 1 or n > len(items) for n in numbers):
            print_items(items)
            print("Pick numbers from the list above.")
            return 2
        picked = [items[n - 1] for n in sorted(set(numbers))]
    if not picked:
        print("Nothing to recover for that year.")
        return 0
    results = pull_items(adb, serial, picked, args.out, progress=print)
    good = sum(1 for r in results if r.ok)
    print(f"Copied {good} of {len(results)} file(s) to: {args.out}")
    return 0 if good == len(results) else 1


def cmd_carve(args):
    kinds = [k.strip() for k in args.types.split(",") if k.strip()]
    last = [0]

    def check(pos):
        if pos - last[0] >= (256 << 20):
            last[0] = pos
            print(f"Scanned {pos >> 20} MB ...", file=sys.stderr)
        return False

    res = carve(args.image, args.out, kinds, check=check)
    print(", ".join(f"{k.upper()} {n}" for k, n in res.counts.items()) + f" -> {res.out_dir}")
    if res.unverified:
        print(f"{res.unverified} video file(s) have an unchecked end and may not play.")
    return 0


def main(argv=None):
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")
    parser = argparse.ArgumentParser(prog="redow", description="Recover your own deleted files from an Android phone (no root), or carve files out of an image.")
    sub = parser.add_subparsers(dest="cmd")
    sub.add_parser("gui", help="open the window (default)")
    sub.add_parser("devices", help="check the phone over USB")
    for name in ("scan", "recover"):
        p = sub.add_parser(name)
        p.add_argument("--year", type=int, default=dt.date.today().year)
        p.add_argument("--by", choices=["file", "trash"], default="file")
        if name == "recover":
            p.add_argument("--out", required=True, help="folder to save to")
            group = p.add_mutually_exclusive_group(required=True)
            group.add_argument("--all", action="store_true")
            group.add_argument("--pick", help="numbers from the scan list, for example 1,3,5")
    c = sub.add_parser("carve", help="deep scan an image file")
    c.add_argument("image")
    c.add_argument("out")
    c.add_argument("--types", default="jpg,png,pdf,mp4")
    args = parser.parse_args(argv)
    if args.cmd in (None, "gui"):
        return run_gui()
    try:
        if args.cmd == "carve":
            return cmd_carve(args)
        adb = find_adb()
        if args.cmd == "devices":
            return cmd_devices(adb)
        if args.cmd == "scan":
            return cmd_scan(adb, args)
        return cmd_recover(adb, args)
    except AdbError as exc:
        print(exc)
        return 1
    except (ValueError, FileNotFoundError) as exc:
        print(exc)
        return 1


if __name__ == "__main__":
    sys.exit(main())
