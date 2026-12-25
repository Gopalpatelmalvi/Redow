import datetime as dt
import os
import shlex
import shutil
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import MagicMock, patch

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

import redow  # noqa: E402


def jpeg_bytes(payload=b"\x00" * 5000):
    # SOI, APP1 with an embedded fake thumbnail that contains an end marker, DQT, SOS, scan data, EOI.
    thumb = b"\xff\xd8\xff\xd9"
    app1_body = b"Exif\x00\x00" + thumb
    app1 = b"\xff\xe1" + (len(app1_body) + 2).to_bytes(2, "big") + app1_body
    dqt = b"\xff\xdb" + (67).to_bytes(2, "big") + b"\x00" * 65
    sos_hdr = b"\xff\xda" + (8).to_bytes(2, "big") + b"\x01\x01\x00\x00\x3f\x00"
    return b"\xff\xd8" + app1 + dqt + sos_hdr + payload + b"\xff\xd9"


def png_bytes(payload=b"\x11" * 2000):
    return b"\x89PNG\r\n\x1a\n" + payload + b"\x00\x00\x00\x00IEND\xaeB`\x82"


def pdf_bytes(body=b"x" * 3000):
    return b"%PDF-1.4\n" + body + b"\n%%EOF\n"


def mp4_bytes(body=b"\x22" * 70000, complete=True):
    ftyp = (24).to_bytes(4, "big") + b"ftyp" + b"isom" + b"\x00\x00\x02\x00" + b"isomavc1"
    mdat = (len(body) + 8).to_bytes(4, "big") + b"mdat" + body
    moov = (16).to_bytes(4, "big") + b"moov" + b"\x00" * 8
    return ftyp + mdat + (moov if complete else b"")


class FakeAdb:
    def __init__(self, stat_text="", devices_text="List of devices attached\nABC123\tdevice\n"):
        self.stat_text = stat_text
        self.devices_text = devices_text
        self.pulls = []

    def __call__(self, adb, args, serial=None, timeout=None):
        if args[:1] == ["devices"]:
            return 0, self.devices_text, ""
        if args[:1] == ["shell"]:
            return 0, self.stat_text, ""
        if args[:1] == ["pull"]:
            self.pulls.append((args[1], args[2]))
            size = self.sizes.get(args[1], 0) if hasattr(self, "sizes") else 0
            if size is None:
                return 1, "", "remote object does not exist"
            with open(args[2], "wb") as f:
                f.write(b"z" * size)
            return 0, "", ""
        return 1, "", ""


class ParsingTests(unittest.TestCase):
    def test_parse_devices(self):
        text = "List of devices attached\nABC\tdevice\nDEF\tunauthorized\n* daemon started\n"
        self.assertEqual(redow.parse_devices(text), [("ABC", "device"), ("DEF", "unauthorized")])

    def test_phone_problem_messages(self):
        self.assertIsNone(redow.phone_problem([("A", "device")]))
        self.assertIn("Allow", redow.phone_problem([("A", "unauthorized")]))
        self.assertIn("No phone", redow.phone_problem([]))

    def test_trash_name_seconds_and_millis(self):
        when, name = redow.parse_trash_name(".trashed-1700000000-holiday.jpg")
        self.assertEqual(name, "holiday.jpg")
        self.assertEqual(when, dt.datetime.fromtimestamp(1700000000))
        when, name = redow.parse_trash_name(".trashed-1700000000123-a-b.mp4")
        self.assertEqual(name, "a-b.mp4")
        self.assertEqual(when, dt.datetime.fromtimestamp(1700000000.123))

    def test_plain_name_has_no_trash_date(self):
        self.assertEqual(redow.parse_trash_name("photo.jpg"), (None, "photo.jpg"))

    def test_safe_filename(self):
        self.assertEqual(redow.safe_filename('a:b?.jpg'), "a_b_.jpg")
        self.assertEqual(redow.safe_filename("CON.txt"), "_CON.txt")


class ScanTests(unittest.TestCase):
    def test_scan_filters_year_and_dedupes(self):
        stat = "\n".join([
            "1767225600|1000|/sdcard/DCIM/.Trash/IMG_1.jpg",
            "1767225600|1000|/sdcard/DCIM/.Trash/IMG_1.jpg",
            "1609459200|500|/sdcard/WhatsApp/Media/WhatsApp Images/Sent/old.jpg",
            "1767225600|40|/sdcard/.trashed-1767225600-notes.pdf",
        ])
        adb = FakeAdb(stat)
        items = redow.scan_phone(adb, "ABC", 2026, "file", runner=adb)
        names = sorted(i.name for i in items)
        self.assertEqual(names, ["IMG_1.jpg", "notes.pdf"])
        pdf = next(i for i in items if i.name == "notes.pdf")
        self.assertEqual(pdf.kind, "Document")
        self.assertIsNotNone(pdf.trashed)

    def test_scan_trash_basis_uses_trash_date(self):
        stat = "1609459200|40|/sdcard/.trashed-1767225600-notes.pdf\n"
        adb = FakeAdb(stat)
        items = redow.scan_phone(adb, "ABC", 2026, "trash", runner=adb)
        self.assertEqual(len(items), 1)
        adb = FakeAdb(stat)
        self.assertEqual(redow.scan_phone(adb, "ABC", 2021, "trash", runner=adb), [])

    def test_pull_restores_name_and_checks_size(self):
        tmp = tempfile.mkdtemp()
        try:
            stat = "1767225600|4|/sdcard/.trashed-1767225600-trip.jpg\n"
            adb = FakeAdb(stat)
            adb.sizes = {"/sdcard/.trashed-1767225600-trip.jpg": 4}
            items = redow.scan_phone(adb, "ABC", 2026, "file", runner=adb)
            results = redow.pull_items(adb, "ABC", items, tmp, runner=adb)
            self.assertTrue(results[0].ok)
            self.assertEqual(os.path.basename(results[0].local), "trip.jpg")
            self.assertEqual(os.path.getsize(results[0].local), 4)
        finally:
            shutil.rmtree(tmp)

    def test_pull_reports_missing_file(self):
        tmp = tempfile.mkdtemp()
        try:
            adb = FakeAdb()
            adb.sizes = {"/sdcard/x.jpg": None}
            item = redow.Item("/sdcard/x.jpg", "x.jpg", 10, dt.datetime(2026, 1, 1), None, "t", "Photo", dt.datetime(2026, 1, 1))
            results = redow.pull_items(adb, "ABC", [item], tmp, runner=adb)
            self.assertFalse(results[0].ok)
        finally:
            shutil.rmtree(tmp)


class CarveTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.jpg = jpeg_bytes()
        self.png = png_bytes()
        self.pdf = pdf_bytes()
        self.mp4 = mp4_bytes()
        self.image = os.path.join(self.tmp, "card.img")
        with open(self.image, "wb") as f:
            f.write(b"\x00" * 5000 + self.jpg + b"\x07" * 3000 + self.png + b"junk" * 100
                    + self.pdf + b"\x00" * 1000 + self.mp4 + b"\x00" * 2000)
        self.out = os.path.join(self.tmp, "out")

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def read_outputs(self, kind):
        names = sorted(n for n in os.listdir(self.out) if n.startswith(kind + "_"))
        return [open(os.path.join(self.out, n), "rb").read() for n in names]

    def test_carves_each_type_byte_exact(self):
        res = redow.carve(self.image, self.out)
        self.assertEqual(res.counts["jpg"], 1)
        self.assertEqual(res.counts["png"], 1)
        self.assertEqual(res.counts["pdf"], 1)
        self.assertEqual(res.counts["mp4"], 1)
        self.assertEqual(self.read_outputs("jpg"), [self.jpg])
        self.assertEqual(self.read_outputs("png"), [self.png])
        self.assertEqual(self.read_outputs("pdf"), [self.pdf])
        self.assertEqual(self.read_outputs("mp4"), [self.mp4])

    def test_source_is_not_changed(self):
        before = open(self.image, "rb").read()
        redow.carve(self.image, self.out)
        self.assertEqual(open(self.image, "rb").read(), before)

    def test_second_run_does_not_overwrite(self):
        redow.carve(self.image, self.out)
        res = redow.carve(self.image, self.out)
        self.assertEqual(res.counts["jpg"], 1)
        self.assertEqual(len(self.read_outputs("jpg")), 1)

    def test_only_selected_types(self):
        res = redow.carve(self.image, self.out, ["png"])
        self.assertEqual(set(res.counts), {"png"})
        self.assertEqual(len(self.read_outputs("png")), 1)
        self.assertFalse(any(n.startswith("jpg_") for n in os.listdir(self.out)))

    def test_truncated_jpeg_is_skipped(self):
        with open(self.image, "wb") as f:
            f.write(b"\x00" * 100 + self.jpg[:-2] + b"\x00" * 100)
        res = redow.carve(self.image, self.out, ["jpg"])
        self.assertEqual(res.counts["jpg"], 0)
        self.assertEqual(res.skipped, 1)

    def test_complete_video_is_verified(self):
        res = redow.carve(self.image, self.out, ["mp4"])
        self.assertEqual(res.unverified, 0)

    def test_cut_off_video_is_counted_unverified(self):
        with open(self.image, "wb") as f:
            f.write(b"\x00" * 100 + mp4_bytes(complete=False) + b"\x00" * 100)
        res = redow.carve(self.image, self.out, ["mp4"])
        self.assertEqual(res.counts["mp4"], 1)
        self.assertEqual(res.unverified, 1)

    def test_cancel_stops_early(self):
        res = redow.carve(self.image, self.out, check=lambda pos: True)
        self.assertTrue(res.cancelled)
        self.assertEqual(res.counts["jpg"], 0)

    def test_raw_drive_is_refused(self):
        with self.assertRaises(ValueError):
            redow.carve("\\\\.\\E:", self.out)

    def test_unknown_type_is_refused(self):
        with self.assertRaises(ValueError):
            redow.carve(self.image, self.out, ["exe"])

    def test_match_across_chunk_boundary(self):
        old = redow.CHUNK
        try:
            redow.CHUNK = 64
            res = redow.carve(self.image, self.out)
            self.assertEqual(self.read_outputs("jpg"), [self.jpg])
            self.assertEqual(self.read_outputs("pdf"), [self.pdf])
            self.assertEqual(res.counts["png"], 1)
        finally:
            redow.CHUNK = old


class CommandLineTests(unittest.TestCase):
    def test_help_exits_cleanly(self):
        with self.assertRaises(SystemExit) as cm:
            redow.main(["--help"])
        self.assertEqual(cm.exception.code, 0)

    def test_recover_rejects_bad_pick(self):
        self.assertIn(redow.main(["recover", "--year", "2026", "--out", "x", "--pick", "abc"]), (1, 2))


def make_item(name, size, remote=None):
    return redow.Item(remote or "/sdcard/DCIM/" + name, name, size, dt.datetime(2026, 1, 1), None, "Test", "Photo", dt.datetime(2026, 1, 1))


class StatusAdb:
    def __init__(self, devices_text, model="Pixel 7", rc=0):
        self.devices_text, self.model, self.rc = devices_text, model, rc
        self.model_calls = 0

    def __call__(self, adb, args, serial=None, timeout=None):
        if args[:1] == ["devices"]:
            return self.rc, self.devices_text, ""
        if args[:2] == ["shell", "getprop"]:
            self.model_calls += 1
            return 0, self.model + "\n", ""
        return 1, "", ""


class StatusTests(unittest.TestCase):
    def test_no_adb_found(self):
        self.assertEqual(redow.adb_status(None).state, "no_adb")

    def test_adb_cannot_start_is_no_adb(self):
        runner = StatusAdb("", rc=127)
        self.assertEqual(redow.adb_status("adb", runner=lambda *a, **k: (127, "", "")).state, "no_adb")

    def test_connected_reports_model(self):
        status = redow.adb_status("adb", runner=StatusAdb("List of devices attached\nABC\tdevice\n", model="SM-A546E"), models={})
        self.assertEqual(status.state, "connected")
        self.assertEqual(status.serial, "ABC")
        self.assertEqual(status.model, "SM-A546E")
        self.assertEqual(redow.status_text(status), "Connected: SM-A546E")

    def test_model_is_asked_once_per_serial(self):
        runner, models = StatusAdb("List of devices attached\nABC\tdevice\n"), {}
        redow.adb_status("adb", runner=runner, models=models)
        redow.adb_status("adb", runner=runner, models=models)
        self.assertEqual(runner.model_calls, 1)

    def test_unauthorized(self):
        runner = StatusAdb("List of devices attached\nABC\tunauthorized\n")
        status = redow.adb_status("adb", runner=runner)
        self.assertEqual(status.state, "unauthorized")
        self.assertIn("allow", redow.status_text(status))

    def test_empty_list_is_disconnected(self):
        status = redow.adb_status("adb", runner=StatusAdb("List of devices attached\n\n"))
        self.assertEqual(status.state, "disconnected")
        self.assertIn("Disconnected", redow.status_text(status))

    def test_offline_is_disconnected(self):
        status = redow.adb_status("adb", runner=StatusAdb("List of devices attached\nABC\toffline\n"))
        self.assertEqual(status.state, "disconnected")

    def test_poller_reports_only_changes(self):
        seen = []
        states = [redow.PhoneStatus("disconnected"), redow.PhoneStatus("disconnected"), redow.PhoneStatus("connected", serial="A", model="M")]
        poller = redow.StatusPoller(lambda: states.pop(0), seen.append)
        for _ in range(3):
            poller.poll_once()
        self.assertEqual([s.state for s in seen], ["disconnected", "connected"])

    def test_poller_ignores_errors(self):
        seen = []

        def broken():
            raise RuntimeError("boom")

        poller = redow.StatusPoller(broken, seen.append)
        self.assertIsNone(poller.poll_once())
        self.assertEqual(seen, [])

    def test_poller_thread_starts_and_stops(self):
        seen = []
        event = threading.Event()

        def get_status():
            event.set()
            return redow.PhoneStatus("connected", serial="A", model="M")

        poller = redow.StatusPoller(get_status, seen.append, interval=0.01)
        poller.start()
        self.assertTrue(event.wait(2))
        poller.stop()
        poller.thread.join(2)
        self.assertFalse(poller.thread.is_alive())
        self.assertEqual(len(seen), 1)


class PreviewTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def test_supported_types(self):
        self.assertTrue(redow.preview_supported("a.JPG"))
        self.assertTrue(redow.preview_supported("b.webp"))
        self.assertFalse(redow.preview_supported("c.mp4"))

    def test_fetch_uses_cache(self):
        adb = FakeAdb()
        adb.sizes = {"/sdcard/DCIM/p.jpg": 5}
        item = make_item("p.jpg", 5)
        first = redow.fetch_preview(adb, "ABC", item, self.tmp, runner=adb)
        second = redow.fetch_preview(adb, "ABC", item, self.tmp, runner=adb)
        self.assertEqual(first, second)
        self.assertEqual(len(adb.pulls), 1)
        self.assertEqual(os.path.getsize(first), 5)

    def test_fetch_refuses_big_file(self):
        with self.assertRaises(redow.AdbError):
            redow.fetch_preview(FakeAdb(), "ABC", make_item("big.jpg", redow.PREVIEW_MAX_BYTES + 1), self.tmp)

    def test_fetch_size_mismatch_is_error(self):
        adb = FakeAdb()
        adb.sizes = {"/sdcard/DCIM/p.jpg": 3}
        with self.assertRaises(redow.AdbError):
            redow.fetch_preview(adb, "ABC", make_item("p.jpg", 5), self.tmp, runner=adb)

    def test_open_folder_creates_and_calls_opener(self):
        target = os.path.join(self.tmp, "new", "folder")
        opened = []
        redow.open_folder(target, opener=opened.append)
        self.assertTrue(os.path.isdir(target))
        self.assertEqual(opened, [target])


class FakePhone:
    """A tiny in-memory phone folder tree for restore tests."""

    def __init__(self, files=None, scan_size=None):
        self.files = dict(files or {})
        self.dirs = set()
        self.broadcasts = []
        self.fail_push = False
        self.scan_size = scan_size

    def __call__(self, adb, args, serial=None, timeout=None):
        if args[:1] == ["push"]:
            if self.fail_push:
                return 1, "", "failed"
            self.files[args[2]] = os.path.getsize(args[1])
            return 0, "", ""
        if args[:1] != ["shell"]:
            return 1, "", ""
        cmd = shlex.split(args[1])
        if cmd[:2] == ["mkdir", "-p"]:
            self.dirs.add(cmd[2])
            return 0, "", ""
        if cmd[:2] == ["ls", "-1"]:
            names = [posixpath_base(p) for p in self.files if os.path.dirname(p) == cmd[2]]
            return (0, "\n".join(names) + "\n", "") if cmd[2] in self.dirs else (1, "", "no such dir")
        if cmd[:1] == ["stat"]:
            if cmd[-1] not in self.files:
                return 1, "", "no such file"
            size = self.files[cmd[-1]] if self.scan_size is None else self.scan_size
            return 0, f"{size}\n", ""
        if cmd[:1] == ["am"]:
            self.broadcasts.append(cmd[-1])
            return 0, "", ""
        return 1, "", ""


def posixpath_base(path):
    return path.rsplit("/", 1)[-1]


class RestoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.local = os.path.join(self.tmp, "a.jpg")
        with open(self.local, "wb") as f:
            f.write(b"x" * 10)
        self.folder = "/sdcard/Pictures/Redow-Recovered/"

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def test_copies_checks_and_scans(self):
        phone = FakePhone()
        results = redow.restore_to_phone("adb", "ABC", [self.local], self.folder, runner=phone)
        remote = "/sdcard/Pictures/Redow-Recovered/a.jpg"
        self.assertTrue(results[0].ok)
        self.assertEqual(results[0].remote, remote)
        self.assertEqual(phone.files[remote], 10)
        self.assertEqual(phone.broadcasts, ["file://" + remote])

    def test_never_overwrites_same_name(self):
        phone = FakePhone({"/sdcard/Pictures/Redow-Recovered/a.jpg": 99})
        results = redow.restore_to_phone("adb", "ABC", [self.local], self.folder, runner=phone)
        self.assertTrue(results[0].ok)
        self.assertEqual(results[0].remote, "/sdcard/Pictures/Redow-Recovered/a (2).jpg")
        self.assertEqual(phone.files["/sdcard/Pictures/Redow-Recovered/a.jpg"], 99)

    def test_size_mismatch_is_reported(self):
        phone = FakePhone(scan_size=4)
        results = redow.restore_to_phone("adb", "ABC", [self.local], self.folder, runner=phone)
        self.assertFalse(results[0].ok)
        self.assertIn("differs", results[0].note)

    def test_push_failure_is_reported(self):
        phone = FakePhone()
        phone.fail_push = True
        results = redow.restore_to_phone("adb", "ABC", [self.local], self.folder, runner=phone)
        self.assertFalse(results[0].ok)
        self.assertEqual(phone.files, {})
        self.assertEqual(phone.broadcasts, [])

    def test_missing_local_file_is_not_pushed(self):
        phone = FakePhone()
        results = redow.restore_to_phone("adb", "ABC", [os.path.join(self.tmp, "gone.jpg")], self.folder, runner=phone)
        self.assertFalse(results[0].ok)
        self.assertEqual(phone.files, {})

    def test_refuses_folder_outside_sdcard(self):
        with self.assertRaises(ValueError):
            redow.restore_to_phone("adb", "ABC", [self.local], "/storage/emulated/0/x", runner=FakePhone())

    def test_validate_phone_dir(self):
        self.assertEqual(redow.validate_phone_dir("/sdcard/Pictures/Redow-Recovered/"), "/sdcard/Pictures/Redow-Recovered")
        for bad in ("/sdcard/", "/sdcard/../etc", "/data/local", "", "sdcard/x"):
            with self.assertRaises(ValueError):
                redow.validate_phone_dir(bad)


class AppSmokeTests(unittest.TestCase):
    def make_app(self):
        tk = MagicMock()
        tk.PhotoImage = MagicMock()
        return redow.App(MagicMock(), tk, MagicMock(), MagicMock(), MagicMock(), MagicMock(), poll=False), tk

    def test_status_updates_badge_and_buttons(self):
        app, _ = self.make_app()
        app._on_status(redow.PhoneStatus("connected", serial="A", model="Pixel 7", adb="adb"))
        app.badge_var.set.assert_called_with("Connected: Pixel 7")
        app.scan_btn.state.assert_called_with(["!disabled"])
        app.restore_btn.state.assert_called_with(["!disabled"])
        app._on_status(redow.PhoneStatus("disconnected"))
        app.scan_btn.state.assert_called_with(["disabled"])
        app.recover_btn.state.assert_called_with(["disabled"])
        app.restore_btn.state.assert_called_with(["disabled"])

    def test_restore_refused_when_not_connected(self):
        app, _ = self.make_app()
        app.on_restore()
        self.assertTrue(app.logbox.insert.called)
        app.messagebox.askyesno.assert_not_called()

    def test_photo_without_pillow_shows_hint_for_jpg(self):
        app, _ = self.make_app()
        with patch.dict(sys.modules, {"PIL": None, "PIL.Image": None, "PIL.ImageTk": None}):
            photo, problem = app._make_photo("x.jpg", ".jpg")
        self.assertIsNone(photo)
        self.assertEqual(problem, redow.PILLOW_HINT)

    def test_png_without_pillow_uses_tk_photoimage(self):
        app, tk = self.make_app()
        fake = MagicMock()
        fake.width.return_value = 1000
        fake.height.return_value = 500
        fake.subsample.return_value = "small"
        app.tk = MagicMock()
        app.tk.PhotoImage.return_value = fake
        with patch.dict(sys.modules, {"PIL": None, "PIL.Image": None, "PIL.ImageTk": None}):
            photo, problem = app._make_photo("x.png", ".png")
        self.assertEqual(photo, "small")
        self.assertIsNone(problem)
        fake.subsample.assert_called_with(3)


if __name__ == "__main__":
    unittest.main()
