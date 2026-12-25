import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import * as L from "../src/logic.js";

const enc = new TextEncoder();
const bytesOf = (...xs) => new Uint8Array(xs);
const memSrc = (buf) => ({
  size: buf.length,
  read: async (off, len) => buf.subarray(off, Math.min(buf.length, off + len)),
});
const concat = (...parts) => {
  const total = parts.reduce((n, p) => n + p.length, 0);
  const out = new Uint8Array(total);
  let o = 0;
  for (const p of parts) {
    out.set(p, o);
    o += p.length;
  }
  return out;
};
const filler = (n, seed = 7) => {
  const out = new Uint8Array(n);
  let x = seed;
  for (let i = 0; i < n; i++) {
    x = (x * 1103515245 + 12345) >>> 0;
    out[i] = (x >>> 16) & 0xff;
  }
  return out;
};

// ---------- trash names ----------

test("parseTrashName reads 10 digit seconds stamp", () => {
  const r = L.parseTrashName(".trashed-1767225600-IMG_1.jpg");
  assert.equal(r.name, "IMG_1.jpg");
  assert.equal(r.trashed.getTime(), 1767225600 * 1000);
});

test("parseTrashName reads 13 digit milliseconds stamp", () => {
  const r = L.parseTrashName(".trashed-1767225600123-photo.png");
  assert.equal(r.name, "photo.png");
  assert.equal(r.trashed.getTime(), 1767225600123);
});

test("parseTrashName leaves normal names alone", () => {
  const r = L.parseTrashName("holiday.jpg");
  assert.equal(r.name, "holiday.jpg");
  assert.equal(r.trashed, null);
});

test("parseTrashName rejects stamps of the wrong length", () => {
  assert.equal(L.parseTrashName(".trashed-12345-x.jpg").trashed, null);
  assert.equal(L.parseTrashName(".trashed-12345-x.jpg").name, ".trashed-12345-x.jpg");
});

// ---------- classify, paths, sizes ----------

test("classify maps extensions to kinds, case-insensitively", () => {
  assert.equal(L.classify("A.JPG"), "Photo");
  assert.equal(L.classify("clip.mp4"), "Video");
  assert.equal(L.classify("voice.opus"), "Audio");
  assert.equal(L.classify("cv.pdf"), "Document");
  assert.equal(L.classify("data.bin"), "Other");
  assert.equal(L.classify("noext"), "Other");
});

test("shq quotes single quotes safely", () => {
  assert.equal(L.shq("a'b c"), "'a'\\''b c'");
});

test("normPath collapses dots and slashes", () => {
  assert.equal(L.normPath("/sdcard//DCIM/./a/../b/"), "/sdcard/DCIM/b");
});

test("humanSize formats bytes, KB, MB", () => {
  assert.equal(L.humanSize(12), "12 B");
  assert.equal(L.humanSize(2048), "2.0 KB");
  assert.equal(L.humanSize(3 * 1024 * 1024), "3.0 MB");
});

// ---------- scan ----------

test("scanCommand quotes the root and adds extra tests", () => {
  const cmd = L.scanCommand("/sdcard/", 6, ["-name", ".trashed-*"]);
  assert.equal(
    cmd,
    "find '/sdcard/' -maxdepth 6 -type f -name '.trashed-*' -exec stat -c '%Y|%s|%n' '{}' + 2>/dev/null",
  );
});

test("scanCommand quotes a folder with spaces", () => {
  const cmd = L.scanCommand("/sdcard/WhatsApp/Media/WhatsApp Images/Sent", 2, []);
  assert.ok(cmd.startsWith("find '/sdcard/WhatsApp/Media/WhatsApp Images/Sent' -maxdepth 2"));
});

test("parseStatLines keeps good rows and skips junk", () => {
  const text = [
    "1767225600|2048|/sdcard/DCIM/a.jpg",
    "garbage line",
    "abc|1|/sdcard/x",
    "1767225600|xx|/sdcard/y",
    "1767225601|5|/sdcard/My|Name.txt",
    "",
  ].join("\n");
  const rows = L.parseStatLines(text);
  assert.equal(rows.length, 2);
  assert.deepEqual(rows[0], { path: "/sdcard/DCIM/a.jpg", mtime: 1767225600, size: 2048 });
  assert.equal(rows[1].path, "/sdcard/My|Name.txt");
});

test("makeItem reads trash stamp and file date separately", () => {
  const it = L.makeItem("/sdcard/.trashed-1735689600-x.jpg", 1767225600, 10, "Phone trash");
  assert.equal(it.name, "x.jpg");
  assert.equal(it.kind, "Photo");
  assert.equal(it.trashed.getUTCFullYear(), 2025);
  assert.equal(it.modified.getTime(), 1767225600 * 1000);
});

test("scanPhone merges places and dedupes paths", async () => {
  const calls = [];
  const run = async (cmd) => {
    calls.push(cmd);
    if (cmd.includes("'/sdcard/'")) {
      return "1767225600|10|/sdcard/.trashed-1767225600-a.jpg\n1767225600|10|/sdcard/.trashed-1767225600-a.jpg\n";
    }
    if (cmd.includes("DCIM/.Trash")) return "1767225600|5|/sdcard/DCIM/.Trash/a.jpg\n";
    return "";
  };
  const items = await L.scanPhone(run);
  assert.equal(calls.length, L.SCAN_PLACES.length);
  assert.equal(items.length, 2);
  assert.equal(items[0].place, "Phone trash");
});

// ---------- year filter ----------

test("filterByYear uses file date by default and defaults to 2026 when asked", () => {
  const items = [
    L.makeItem("/sdcard/a.jpg", Date.UTC(2026, 2, 1) / 1000, 1, "x"),
    L.makeItem("/sdcard/b.jpg", Date.UTC(2025, 2, 1) / 1000, 1, "x"),
  ];
  const r = L.filterByYear(items, L.DEFAULT_YEAR);
  assert.equal(L.DEFAULT_YEAR, 2026);
  assert.equal(r.length, 1);
  assert.equal(r[0].name, "a.jpg");
});

test("filterByYear with trash basis uses the trash stamp", () => {
  const items = [
    L.makeItem("/sdcard/.trashed-" + Math.floor(Date.UTC(2026, 5, 1) / 1000) + "-a.jpg", Date.UTC(2020, 0, 1) / 1000, 1, "x"),
    L.makeItem("/sdcard/b.jpg", Date.UTC(2026, 5, 1) / 1000, 1, "x"),
  ];
  const r = L.filterByYear(items, 2026, "trash");
  assert.equal(r.length, 1);
  assert.equal(r[0].name, "a.jpg");
});

test("filterByYear sorts newest first", () => {
  const items = [
    L.makeItem("/sdcard/old.jpg", Date.UTC(2026, 0, 1) / 1000, 1, "x"),
    L.makeItem("/sdcard/new.jpg", Date.UTC(2026, 11, 1) / 1000, 1, "x"),
  ];
  const r = L.filterByYear(items, 2026);
  assert.deepEqual(r.map((x) => x.name), ["new.jpg", "old.jpg"]);
});

test("yearsAvailable always includes the default year", () => {
  const items = [L.makeItem("/sdcard/a.jpg", Date.UTC(2024, 0, 1) / 1000, 1, "x")];
  assert.deepEqual(L.yearsAvailable(items), [2026, 2024]);
});

// ---------- names ----------

test("safeFilename removes Windows-bad characters and reserved names", () => {
  assert.equal(L.safeFilename('a<b>:c"d/e\\f|g?h*i.jpg'), "a_b__c_d_e_f_g_h_i.jpg");
  assert.equal(L.safeFilename("CON.txt"), "_CON.txt");
  assert.equal(L.safeFilename("name. "), "name");
  assert.equal(L.safeFilename("   "), "file");
  assert.equal(L.safeFilename("tab\tname.txt"), "tab_name.txt");
});

test("uniqueName adds numbers before the extension and records names", () => {
  const taken = new Set(["a.jpg"]);
  assert.equal(L.uniqueName("a.jpg", taken), "a (2).jpg");
  assert.equal(L.uniqueName("a.jpg", taken), "a (3).jpg");
  assert.equal(L.uniqueName("b", taken), "b");
  assert.ok(taken.has("b"));
});

test("validatePhoneDir accepts /sdcard paths and refuses others", () => {
  assert.equal(L.validatePhoneDir("/sdcard/Pictures/Redow-Recovered/"), "/sdcard/Pictures/Redow-Recovered");
  assert.throws(() => L.validatePhoneDir("/data/local/tmp"));
  assert.throws(() => L.validatePhoneDir("/sdcard/"));
  assert.throws(() => L.validatePhoneDir("/sdcard/../data"));
  assert.throws(() => L.validatePhoneDir(""));
});

// ---------- restore ----------

test("restoreFiles pushes unique names, checks sizes and never overwrites", async () => {
  const pushed = [];
  const commands = [];
  const io = {
    run: async (cmd) => {
      commands.push(cmd);
      if (cmd.startsWith("ls -1")) return "a.jpg\n";
      if (cmd.startsWith("stat -c %s")) return cmd.includes("a (2).jpg") ? "3" : "99";
      return "";
    },
    push: async (remote, bytes) => {
      pushed.push([remote, bytes.length]);
    },
  };
  const files = [
    { name: "a.jpg", bytes: bytesOf(1, 2, 3) },
    { name: "b.jpg", bytes: bytesOf(1, 2, 3) },
  ];
  const res = await L.restoreFiles(io, files, "/sdcard/Pictures/Redow-Recovered/");
  assert.deepEqual(pushed, [
    ["/sdcard/Pictures/Redow-Recovered/a (2).jpg", 3],
    ["/sdcard/Pictures/Redow-Recovered/b.jpg", 3],
  ]);
  assert.equal(res[0].ok, true);
  assert.equal(res[1].ok, false);
  assert.match(res[1].note, /size alag/);
  assert.ok(commands.some((c) => c.includes("MEDIA_SCANNER_SCAN_FILE")));
  assert.ok(commands[0].startsWith("mkdir -p '/sdcard/Pictures/Redow-Recovered'"));
});

test("restoreFiles refuses a folder outside /sdcard before touching the phone", async () => {
  let touched = false;
  const io = { run: async () => (touched = true), push: async () => (touched = true) };
  await assert.rejects(L.restoreFiles(io, [{ name: "a", bytes: bytesOf(1) }], "/data/x"));
  assert.equal(touched, false);
});

test("restoreFiles reports a failed push and continues", async () => {
  const io = {
    run: async (cmd) => (cmd.startsWith("ls -1") ? "" : cmd.startsWith("stat") ? "1" : ""),
    push: async (remote) => {
      if (remote.endsWith("bad.jpg")) throw new Error("no");
    },
  };
  const res = await L.restoreFiles(io, [
    { name: "bad.jpg", bytes: bytesOf(1) },
    { name: "ok.jpg", bytes: bytesOf(1) },
  ], "/sdcard/Pictures/Redow-Recovered");
  assert.equal(res[0].ok, false);
  assert.equal(res[1].ok, true);
});

// ---------- zip and crc ----------

test("crc32 matches the standard check value", () => {
  assert.equal(L.crc32(enc.encode("123456789")), 0xcbf43926);
});

test("buildZip writes a zip that python's zipfile accepts", async () => {
  const { writeFileSync, mkdtempSync } = await import("node:fs");
  const { tmpdir } = await import("node:os");
  const { join } = await import("node:path");
  const { execFileSync } = await import("node:child_process");
  const blob = L.buildZip([
    { name: "one.jpg", bytes: enc.encode("hello world") },
    { name: "two (2).png", bytes: filler(70000) },
    { name: "empty.txt", bytes: new Uint8Array(0) },
  ], new Date(2026, 5, 1, 10, 20, 30));
  const dir = mkdtempSync(join(tmpdir(), "redow-zip-"));
  const path = join(dir, "t.zip");
  writeFileSync(path, Buffer.from(await blob.arrayBuffer()));
  const out = execFileSync("python3", ["-I", "-m", "zipfile", "-t", path], { encoding: "utf8" });
  assert.equal(out.trim(), "Done testing");
  const list = execFileSync("python3", ["-I", "-c",
    "import zipfile,sys;z=zipfile.ZipFile(sys.argv[1]);print('|'.join(f'{i.filename}:{i.file_size}' for i in z.infolist()))", path],
    { encoding: "utf8" }).trim();
  assert.equal(list, "one.jpg:11|two (2).png:70000|empty.txt:0");
});

// ---------- carving ----------

// A JPEG with a real APP0 segment, a start-of-scan segment, entropy-coded data with no 0xFF bytes, and EOI.
const jpgBytes = (body) => {
  const entropy = filler(body, 3).map((b) => (b === 0xff ? 0 : b));
  return concat(
    bytesOf(0xff, 0xd8),
    bytesOf(0xff, 0xe0, 0x00, 0x10, 0x4a, 0x46, 0x49, 0x46, 0x00, 0x01, 0x01, 0x00, 0x00, 0x01, 0x00, 0x01, 0x00, 0x00),
    bytesOf(0xff, 0xda, 0x00, 0x08, 0x01, 0x01, 0x00, 0x00, 0x3f, 0x00),
    entropy,
    bytesOf(0xff, 0xd9),
  );
};
const pngBytes = (body) => concat(
  bytesOf(0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a),
  filler(body, 5),
  bytesOf(0x49, 0x45, 0x4e, 0x44, 0xae, 0x42, 0x60, 0x82),
);
const pdfBytes = (body) => concat(enc.encode("%PDF-1.4\n"), filler(body, 9), enc.encode("\n%%EOF\n"));
const mp4Box = (type, body) => {
  const b = new Uint8Array(8 + body.length);
  new DataView(b.buffer).setUint32(0, b.length);
  b.set(enc.encode(type), 4);
  b.set(body, 8);
  return b;
};
const mp4Bytes = (body) => concat(
  mp4Box("ftyp", enc.encode("isom\x00\x00\x02\x00isomiso2")),
  mp4Box("mdat", filler(body, 11)),
  mp4Box("moov", filler(40, 2)),
);

test("carve finds a JPEG, PNG, PDF and MP4 inside junk", async () => {
  const junk = filler(5000, 1);
  const buf = concat(
    junk, jpgBytes(70000), junk,
    pngBytes(70000), junk,
    pdfBytes(70000), junk,
    mp4Bytes(200000), junk,
  );
  const res = await L.carve(memSrc(buf));
  assert.equal(res.counts.jpg, 1);
  assert.equal(res.counts.png, 1);
  assert.equal(res.counts.pdf, 1);
  assert.equal(res.counts.mp4, 1);
  assert.equal(res.unverified, 0);
  const jpg = res.found.find((f) => f.kind === "jpg");
  assert.equal(jpg.size, jpgBytes(70000).length);
  assert.match(jpg.name, /^jpg_\d{12}\.jpg$/);
  // carved bytes equal the original image
  assert.deepEqual(buf.subarray(jpg.start, jpg.end), jpgBytes(70000));
});

test("carve skips a tiny JPEG below the minimum size", async () => {
  const buf = concat(jpgBytes(0), filler(10));
  const res = await L.carve(memSrc(buf));
  assert.equal(res.counts.jpg, 0);
  assert.equal(res.skipped, 1);
});

test("carve skips a fake JPEG header with no valid segments", async () => {
  const buf = concat(bytesOf(0xff, 0xd8, 0xff, 0xe0, 0, 0x10), filler(100, 4), filler(10));
  const res = await L.carve(memSrc(buf));
  assert.equal(res.counts.jpg, 0);
});

test("carve marks an MP4 without a moov box as unverified", async () => {
  const buf = concat(mp4Box("ftyp", enc.encode("isom\x00\x00\x02\x00isomiso2")), mp4Box("mdat", filler(100000, 3)));
  const res = await L.carve(memSrc(buf));
  assert.equal(res.counts.mp4, 1);
  assert.equal(res.unverified, 1);
});

test("carve finds a header that sits beyond the first read window", async () => {
  // Header starts past one CHUNK, so the first read cannot see it; the next window must.
  const pad = filler(L.CHUNK + 20, 2).map((b) => (b === 0xff ? 0 : b));
  const buf = concat(pad, jpgBytes(80000));
  const res = await L.carve(memSrc(buf), { kinds: ["jpg"] });
  assert.equal(res.counts.jpg, 1);
  assert.equal(res.found[0].start, L.CHUNK + 20);
});

test("carve rejects an unknown kind", async () => {
  await assert.rejects(L.carve(memSrc(new Uint8Array(10)), { kinds: ["exe"] }));
});

test("carve honours cancellation", async () => {
  const buf = concat(jpgBytes(70000), filler(10));
  const res = await L.carve(memSrc(buf), { check: () => true });
  assert.equal(res.cancelled, true);
  assert.equal(res.found.length, 0);
});

test("carve never writes: the source is only read", async () => {
  const buf = concat(jpgBytes(70000));
  const before = Buffer.from(buf);
  await L.carve(memSrc(buf));
  assert.deepEqual(Buffer.from(buf), before);
});

test("indexOfBytes finds the first match", () => {
  assert.equal(L.indexOfBytes(bytesOf(1, 2, 1, 2, 3), bytesOf(2, 3)), 3);
  assert.equal(L.indexOfBytes(bytesOf(1, 2), bytesOf(9)), -1);
});

// ---------- files that ship with the app ----------

test("the bundled logic matches redow.py's constants", () => {
  const py = readFileSync(
    fileURLToPath(new URL("../../projects/redow/redow.py", import.meta.url)),
    "utf8",
  );
  assert.ok(py.includes(".trashed-(\\d{10}|\\d{13})-(.+)$"), "trash pattern");
  assert.equal(L.TRASH_RE.source, "^\\.trashed-(\\d{10}|\\d{13})-(.+)$");
  assert.equal(L.SCAN_PLACES.length, 13);
  assert.equal(L.DEFAULT_PHONE_DIR, "/sdcard/Pictures/Redow-Recovered/");
});
