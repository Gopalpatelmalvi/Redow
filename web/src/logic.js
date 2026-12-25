// Redow web: pure logic. No USB, no DOM. Mirrors redow.py so the two versions agree.
// Everything here runs on plain values, so it can be unit-tested in Node with a fake phone.

export const DEFAULT_YEAR = 2026;
export const DEFAULT_PHONE_DIR = "/sdcard/Pictures/Redow-Recovered/";
export const PHONE_ROOT = "/sdcard/";
export const PREVIEW_MAX_BYTES = 30 * 1024 * 1024;
export const PREVIEW_EXTS = [".jpg", ".jpeg", ".png", ".gif", ".webp"];
export const SYNC_CHUNK = 64 * 1024; // adb sync packets stay under 64 KB
export const CHUNK = 8 * 1024 * 1024; // carving reads the image in 8 MB steps

// Places on the phone where deleted or hidden copies usually sit: label, folder, depth, extra find tests.
export const SCAN_PLACES = [
  ["Phone trash", "/sdcard/", 6, ["-name", ".trashed-*"]],
  ["Phone trash", "/sdcard/.Trash", 4, []],
  ["Phone trash", "/sdcard/Android/.Trash", 4, []],
  ["Gallery trash", "/sdcard/DCIM/.Trash", 3, []],
  ["Gallery trash", "/sdcard/Pictures/.Trash", 3, []],
  ["Thumbnails", "/sdcard/DCIM/.thumbnails", 3, []],
  ["Thumbnails", "/sdcard/Pictures/.thumbnails", 3, []],
  ["WhatsApp Sent", "/sdcard/WhatsApp/Media/WhatsApp Images/Sent", 2, []],
  ["WhatsApp Sent", "/sdcard/WhatsApp/Media/WhatsApp Video/Sent", 2, []],
  ["WhatsApp Private", "/sdcard/Android/media/com.whatsapp/WhatsApp/Media/WhatsApp Images/Private", 2, []],
  ["WhatsApp Status", "/sdcard/WhatsApp/Media/.Statuses", 2, []],
  ["WhatsApp Status", "/sdcard/Android/media/com.whatsapp/WhatsApp/Media/.Statuses", 2, []],
  ["App cache", "/sdcard/Android/data", 5, ["-path", "*/cache/*"]],
];

export const TRASH_RE = /^\.trashed-(\d{10}|\d{13})-(.+)$/;

export const TYPE_EXTS = {
  Photo: [".jpg", ".jpeg", ".png", ".heic", ".heif", ".gif", ".webp", ".bmp", ".dng"],
  Video: [".mp4", ".3gp", ".mkv", ".mov", ".avi", ".webm", ".m4v"],
  Audio: [".mp3", ".m4a", ".aac", ".ogg", ".opus", ".wav", ".amr"],
  Document: [".pdf", ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx", ".txt", ".csv", ".odt"],
};

export const MIME_BY_EXT = {
  ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png", ".gif": "image/gif", ".webp": "image/webp",
  ".mp4": "video/mp4", ".pdf": "application/pdf",
};

// ---------- small helpers ----------

/** Shell-quote one argument for the phone's sh (same idea as shlex.quote). */
export function shq(value) {
  return "'" + String(value).replace(/'/g, "'\\''") + "'";
}

/** posixpath.normpath for absolute unix paths. */
export function normPath(path) {
  const abs = String(path).startsWith("/");
  const out = [];
  for (const seg of String(path).split("/")) {
    if (!seg || seg === ".") continue;
    if (seg === "..") {
      if (out.length && out[out.length - 1] !== "..") out.pop();
      else if (!abs) out.push("..");
    } else {
      out.push(seg);
    }
  }
  const joined = out.join("/");
  return abs ? "/" + joined : joined || ".";
}

/** posixpath.splitext: returns [stem, ext] where ext is lowercase-free as written. */
export function splitExt(name) {
  const dot = name.lastIndexOf(".");
  if (dot <= 0) return [name, ""];
  return [name.slice(0, dot), name.slice(dot)];
}

export function extOf(name) {
  return splitExt(name)[1].toLowerCase();
}

export function baseName(path) {
  return path.slice(path.lastIndexOf("/") + 1);
}

export function humanSize(n) {
  const units = ["B", "KB", "MB"];
  let v = n;
  for (const unit of units) {
    if (v < 1024) return unit === "B" ? `${v} B` : `${v.toFixed(1)} ${unit}`;
    v /= 1024;
  }
  return `${v.toFixed(1)} GB`;
}

export function pad2(n) {
  return String(n).padStart(2, "0");
}

export function formatDate(d) {
  return `${d.getFullYear()}-${pad2(d.getMonth() + 1)}-${pad2(d.getDate())} ${pad2(d.getHours())}:${pad2(d.getMinutes())}`;
}

// ---------- names and classification ----------

export function classify(name) {
  const ext = extOf(name);
  for (const [kind, exts] of Object.entries(TYPE_EXTS)) {
    if (exts.includes(ext)) return kind;
  }
  return "Other";
}

/** '.trashed-<10 or 13 digit stamp>-<name>' -> { trashed: Date|null, name: original name }. */
export function parseTrashName(base) {
  const m = TRASH_RE.exec(base);
  if (!m) return { trashed: null, name: base };
  const stamp = m[1];
  const seconds = stamp.length === 13 ? Number(stamp) / 1000 : Number(stamp);
  const d = new Date(seconds * 1000);
  return { trashed: Number.isNaN(d.getTime()) ? null : d, name: m[2] };
}

export function safeFilename(name) {
  let clean = String(name).replace(/[<>:"/\\|?*\x00-\x1f]/g, "_").trim().replace(/[. ]+$/, "");
  if (!clean) return "file";
  const reserved = new Set(["CON", "PRN", "AUX", "NUL"]);
  for (const p of ["COM", "LPT"]) for (let i = 1; i <= 9; i++) reserved.add(p + i);
  if (reserved.has(clean.split(".")[0].toUpperCase())) clean = "_" + clean;
  return clean;
}

/** Returns a name not yet in `taken` ("photo (2).jpg", ...) and adds it to `taken`. */
export function uniqueName(name, taken) {
  const [stem, ext] = splitExt(name);
  let candidate = name;
  let n = 2;
  while (taken.has(candidate)) {
    candidate = `${stem} (${n})${ext}`;
    n++;
  }
  taken.add(candidate);
  return candidate;
}

// ---------- phone scan ----------

export function scanCommand(root, depth, extra) {
  const parts = ["find", shq(root), "-maxdepth", String(depth), "-type", "f", ...extra.map((x) => (x.startsWith("-") ? x : shq(x)))];
  parts.push("-exec", "stat", "-c", shq("%Y|%s|%n"), shq("{}"), "+", "2>/dev/null");
  return parts.join(" ");
}

/** Parses lines of 'mtime|size|path' from stat. Ignores anything else. */
export function parseStatLines(text) {
  const rows = [];
  for (const raw of String(text).split("\n")) {
    const line = raw.trim();
    const a = line.indexOf("|");
    if (a < 0) continue;
    const b = line.indexOf("|", a + 1);
    if (b < 0) continue;
    const mt = line.slice(0, a);
    const sz = line.slice(a + 1, b);
    if (!/^\d+$/.test(mt) || !/^\d+$/.test(sz)) continue;
    rows.push({ path: normPath(line.slice(b + 1)), mtime: Number(mt), size: Number(sz) });
  }
  return rows;
}

export function makeItem(path, mtime, size, place) {
  const { trashed, name } = parseTrashName(baseName(path));
  const modified = new Date(mtime * 1000);
  if (Number.isNaN(modified.getTime())) return null;
  return { remote: path, name, size, modified, trashed, place, kind: classify(name) };
}

/**
 * Reads every known place through `run(command) -> Promise<stdout>`. Returns all unique files,
 * whatever their year; the year and date basis are applied later by filterByYear.
 */
export async function scanPhone(run, { progress } = {}) {
  const seen = new Map();
  for (const [label, root, depth, extra] of SCAN_PLACES) {
    if (progress) progress(label);
    const out = await run(scanCommand(root, depth, extra));
    for (const row of parseStatLines(out)) {
      if (seen.has(row.path)) continue;
      const item = makeItem(row.path, row.mtime, row.size, label);
      if (item) seen.set(row.path, item);
    }
  }
  return [...seen.values()];
}

export function itemDate(item, basis = "file") {
  return basis === "trash" ? item.trashed : item.modified;
}

/** Files whose date (file date, or trash date for trashed files) falls in `year`, newest first. */
export function filterByYear(items, year, basis = "file") {
  return items
    .map((it) => ({ ...it, date: itemDate(it, basis) }))
    .filter((it) => it.date && it.date.getFullYear() === Number(year))
    .sort((a, b) => b.date - a.date);
}

/** Years that have at least one file for this basis, plus the default year, newest first. */
export function yearsAvailable(items, basis = "file", extra = DEFAULT_YEAR) {
  const years = new Set([Number(extra)]);
  for (const it of items) {
    const d = itemDate(it, basis);
    if (d) years.add(d.getFullYear());
  }
  return [...years].sort((a, b) => b - a);
}

export function previewable(name) {
  return PREVIEW_EXTS.includes(extOf(name));
}

export function mimeFor(name) {
  return MIME_BY_EXT[extOf(name)] || "application/octet-stream";
}

// ---------- put back on the phone ----------

export function validatePhoneDir(path) {
  const clean = normPath(String(path || "").trim());
  if (!clean.startsWith(PHONE_ROOT) || clean.length <= PHONE_ROOT.length || /[\x00-\x1f]/.test(clean)) {
    throw new Error("Phone folder /sdcard/ se shuru hona chahiye (jaise /sdcard/Pictures/Redow-Recovered/).");
  }
  return clean;
}

export function parseSize(text) {
  const t = String(text || "").trim();
  return /^\d+$/.test(t) ? Number(t) : null;
}

/**
 * Copies PC files into a phone folder through `io`:
 *   io.run(command) -> stdout, io.push(remotePath, bytes) -> void.
 * Existing names are never overwritten. The size is checked on the phone afterwards.
 */
export async function restoreFiles(io, files, phoneDir, { progress } = {}) {
  const folder = validatePhoneDir(phoneDir);
  await io.run(`mkdir -p ${shq(folder)}`);
  const listing = await io.run(`ls -1 ${shq(folder)}`);
  const taken = new Set(
    String(listing)
      .split("\n")
      .map((s) => s.trim())
      .filter(Boolean),
  );
  const results = [];
  for (const file of files) {
    const name = safeFilename(file.name);
    const remoteName = uniqueName(name, taken);
    const remote = `${folder}/${remoteName}`;
    if (progress) progress(`Wapas daal rahe hain: ${name} ...`);
    try {
      await io.push(remote, file.bytes);
    } catch {
      results.push({ name, remote, ok: false, note: "phone ne file nahi li" });
      if (progress) progress(`Problem: ${name} - phone ne file nahi li`);
      continue;
    }
    const got = parseSize(await io.run(`stat -c %s ${shq(remote)}`));
    await io.run(`am broadcast -a android.intent.action.MEDIA_SCANNER_SCAN_FILE -d ${shq("file://" + remote)}`);
    const size = file.bytes.length;
    let ok;
    let note;
    if (got === size) {
      ok = true;
      note = `phone par ${remoteName} ke naam se, size check ho gaya`;
    } else if (got === null) {
      ok = false;
      note = "copy ho gayi, par phone par size check nahi hua; gallery mein dekho";
    } else {
      ok = false;
      note = `phone par size alag hai (${got} / ${size} bytes); copy adhoori ho sakti hai`;
    }
    results.push({ name, remote, ok, note });
    if (progress) progress(`  ${ok ? "OK" : "Problem"}: ${name} - ${note}`);
  }
  return results;
}

// ---------- CRC and zip (stored, no compression: photos and videos are already packed) ----------

const CRC_TABLE = (() => {
  const t = new Uint32Array(256);
  for (let n = 0; n < 256; n++) {
    let c = n;
    for (let k = 0; k < 8; k++) c = c & 1 ? 0xedb88320 ^ (c >>> 1) : c >>> 1;
    t[n] = c >>> 0;
  }
  return t;
})();

export function crc32(bytes) {
  let c = 0xffffffff;
  for (let i = 0; i < bytes.length; i++) c = CRC_TABLE[(c ^ bytes[i]) & 0xff] ^ (c >>> 8);
  return (c ^ 0xffffffff) >>> 0;
}

/** entries: [{ name, bytes: Uint8Array }]. Returns a Blob holding a valid zip file. */
export function buildZip(entries, now = new Date()) {
  const enc = new TextEncoder();
  const dosTime = ((now.getHours() << 11) | (now.getMinutes() << 5) | (now.getSeconds() >> 1)) & 0xffff;
  const dosDate = (((now.getFullYear() - 1980) << 9) | ((now.getMonth() + 1) << 5) | now.getDate()) & 0xffff;
  const parts = [];
  const central = [];
  let offset = 0;
  for (const e of entries) {
    const nameBytes = enc.encode(e.name);
    const size = e.bytes.length;
    const crc = crc32(e.bytes);
    if (offset + 30 + nameBytes.length + size >= 0xffffffff) throw new Error("Files bahut badi hain ek zip mein (4 GB se upar).");
    const lh = new DataView(new ArrayBuffer(30));
    lh.setUint32(0, 0x04034b50, true);
    lh.setUint16(4, 20, true);
    lh.setUint16(6, 0x0800, true); // names are UTF-8
    lh.setUint16(8, 0, true); // stored
    lh.setUint16(10, dosTime, true);
    lh.setUint16(12, dosDate, true);
    lh.setUint32(14, crc, true);
    lh.setUint32(18, size, true);
    lh.setUint32(22, size, true);
    lh.setUint16(26, nameBytes.length, true);
    lh.setUint16(28, 0, true);
    parts.push(new Uint8Array(lh.buffer), nameBytes, e.bytes);

    const cd = new DataView(new ArrayBuffer(46));
    cd.setUint32(0, 0x02014b50, true);
    cd.setUint16(4, 20, true);
    cd.setUint16(6, 20, true);
    cd.setUint16(8, 0x0800, true);
    cd.setUint16(10, 0, true);
    cd.setUint16(12, dosTime, true);
    cd.setUint16(14, dosDate, true);
    cd.setUint32(16, crc, true);
    cd.setUint32(20, size, true);
    cd.setUint32(24, size, true);
    cd.setUint16(28, nameBytes.length, true);
    cd.setUint32(42, offset, true);
    central.push(new Uint8Array(cd.buffer), nameBytes);
    offset += 30 + nameBytes.length + size;
  }
  const cdSize = central.reduce((n, p) => n + p.length, 0);
  const end = new DataView(new ArrayBuffer(22));
  end.setUint32(0, 0x06054b50, true);
  end.setUint16(8, entries.length, true);
  end.setUint16(10, entries.length, true);
  end.setUint32(12, cdSize, true);
  end.setUint32(16, offset, true);
  return new Blob([...parts, ...central, new Uint8Array(end.buffer)], { type: "application/zip" });
}

// ---------- deep scan: signature carving (read-only) ----------

export class Cancelled extends Error {}

export function indexOfBytes(hay, needle, from = 0) {
  const n = needle.length;
  const last = hay.length - n;
  let i = from;
  while (i <= last) {
    i = hay.indexOf(needle[0], i);
    if (i === -1 || i > last) return -1;
    let k = 1;
    while (k < n && hay[i + k] === needle[k]) k++;
    if (k === n) return i;
    i++;
  }
  return -1;
}

const ascii = (s) => Array.from(s, (c) => c.charCodeAt(0));
const u32 = (b, o) => ((b[o] << 24) | (b[o + 1] << 16) | (b[o + 2] << 8) | b[o + 3]) >>> 0;
const u64 = (b, o) => u32(b, o) * 4294967296 + u32(b, o + 4);

/** Earliest header at or after `start` that begins before `limit`: { pos, kind } or null. */
export async function findNext(src, start, limit, headers, check) {
  const maxLen = Math.max(...headers.map((h) => h.bytes.length));
  const end = Math.min(src.size, limit + maxLen - 1);
  let p = start;
  while (p < limit) {
    if (check && check(p)) throw new Cancelled();
    const len = Math.min(CHUNK + maxLen - 1, end - p);
    if (len <= 0) return null;
    const buf = await src.read(p, len);
    if (!buf.length) return null;
    let best = null;
    for (const h of headers) {
      const i = indexOfBytes(buf, h.bytes, 0);
      if (i !== -1 && (best === null || i < best.i)) best = { i, kind: h.kind };
    }
    if (best) {
      const pos = p + best.i;
      return pos < limit ? { pos, kind: best.kind } : null;
    }
    p += CHUNK;
  }
  return null;
}

/** First (or last) offset of `marker` that ends before `stop`, or null. */
export async function findMarker(src, start, stop, marker, last, check) {
  let p = start;
  let found = null;
  while (p < stop) {
    if (check && check(p)) throw new Cancelled();
    const len = Math.min(CHUNK + marker.length - 1, stop - p);
    const buf = await src.read(p, len);
    if (!buf.length) break;
    let i = indexOfBytes(buf, marker, 0);
    while (i !== -1) {
      const abs = p + i;
      if (abs + marker.length <= stop) {
        if (!last) return abs;
        found = abs;
      }
      i = indexOfBytes(buf, marker, i + 1);
    }
    p += CHUNK;
  }
  return found;
}

const validJpg = (h) => h.length >= 4 && h[0] === 0xff && h[1] === 0xd8 && h[2] === 0xff &&
  [0xc0, 0xc2, 0xc4, 0xdb, 0xe0, 0xe1, 0xe2, 0xe3, 0xe8, 0xee, 0xfe].includes(h[3]);
const validPng = (h) => h.length >= 8 && indexOfBytes(h.subarray(0, 8), [0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]) === 0;
const validPdf = (h) => h.length >= 8 && String.fromCharCode(...h.subarray(0, 5)) === "%PDF-" && h[5] >= 0x30 && h[5] <= 0x39;
const MP4_BRANDS = ["isom", "iso2", "iso3", "iso4", "iso5", "iso6", "mp41", "mp42", "avc1", "M4V ", "M4A ", "qt  ", "3gp4", "3gp5", "3gp6", "3gg6", "dash", "msdh"];
const validMp4 = (h) => h.length >= 12 && String.fromCharCode(...h.subarray(4, 8)) === "ftyp" &&
  MP4_BRANDS.includes(String.fromCharCode(...h.subarray(8, 12))) && u32(h, 0) >= 8;

async function endJpeg(src, start, limit, check) {
  let pos = start + 2;
  while (pos + 4 <= limit) {
    const b = await src.read(pos, 4);
    if (b.length < 4 || b[0] !== 0xff) return null;
    const m = b[1];
    if (m === 0xff) {
      pos += 1;
      continue;
    }
    if (m === 0xd9) return { end: pos + 2, verified: true };
    if (m === 0xd8 || m === 0x01 || (m >= 0xd0 && m <= 0xd7)) {
      pos += 2;
      continue;
    }
    const seg = (b[2] << 8) | b[3];
    if (seg < 2) return null;
    pos += 2 + seg;
    if (m === 0xda) {
      const hit = await findMarker(src, pos, limit, [0xff, 0xd9], false, check);
      return hit !== null ? { end: hit + 2, verified: true } : null;
    }
  }
  return null;
}

const PNG_END = [0x49, 0x45, 0x4e, 0x44, 0xae, 0x42, 0x60, 0x82]; // IEND plus its CRC
async function endPng(src, start, limit, check) {
  const hit = await findMarker(src, start, limit, PNG_END, false, check);
  return hit !== null ? { end: hit + 8, verified: true } : null;
}

async function endPdf(src, start, limit, check) {
  const nxt = await findNext(src, start + 8, limit, [{ kind: "pdf", bytes: ascii("%PDF-") }], check);
  const stop = nxt ? nxt.pos : limit;
  const hit = await findMarker(src, start, stop, ascii("%%EOF"), true, check);
  if (hit === null) return null;
  let end = hit + 5;
  const tail = await src.read(end, 2);
  for (const byte of tail) {
    if (byte !== 10 && byte !== 13) break;
    end++;
  }
  return { end, verified: true };
}

/** Walks the top-level boxes. Complete when the last box read is 'moov' (the index); otherwise a cut-off guess. */
async function endMp4(src, start, limit) {
  let pos = start;
  let lastKind = null;
  let lastEnd = null;
  while (pos + 8 <= limit) {
    const head = await src.read(pos, 16);
    if (head.length < 8) break;
    let size = u32(head, 0);
    const kind = head.subarray(4, 8);
    if (!Array.from(kind).every((c) => c >= 0x20 && c < 0x7f)) break;
    if (size === 1) {
      if (head.length < 16) break;
      size = u64(head, 8);
    }
    if (size < 8) break;
    pos += size;
    if (pos > limit) {
      lastEnd = limit;
      break;
    }
    lastKind = String.fromCharCode(...kind);
    lastEnd = pos;
  }
  if (lastEnd === null) return null;
  return { end: lastEnd, verified: lastKind === "moov" };
}

export const SIGNATURES = {
  jpg: { ext: "jpg", header: [0xff, 0xd8, 0xff], adjust: 0, valid: validJpg, maxSize: 30 << 20, minSize: 4096, finder: endJpeg },
  png: { ext: "png", header: [0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a], adjust: 0, valid: validPng, maxSize: 30 << 20, minSize: 1024, finder: endPng },
  pdf: { ext: "pdf", header: ascii("%PDF-"), adjust: 0, valid: validPdf, maxSize: 200 << 20, minSize: 2048, finder: endPdf },
  mp4: { ext: "mp4", header: ascii("ftyp"), adjust: -4, valid: validMp4, maxSize: 300 << 20, minSize: 65536, finder: endMp4 },
};

/**
 * Read-only carving. src = { size, read(offset, length) -> Promise<Uint8Array> }.
 * Returns found entries with byte ranges; nothing is written here.
 */
export async function carve(src, { kinds = Object.keys(SIGNATURES), check, onFound } = {}) {
  const bad = kinds.filter((k) => !SIGNATURES[k]);
  if (bad.length) throw new Error("Unknown file type: " + bad.join(", "));
  const headers = kinds.map((k) => ({ kind: k, bytes: SIGNATURES[k].header }));
  const total = src.size;
  const counts = Object.fromEntries(kinds.map((k) => [k, 0]));
  const found = [];
  let unverified = 0;
  let skipped = 0;
  let cancelled = false;
  let pos = 0;
  try {
    while (pos < total) {
      const hit = await findNext(src, pos, total, headers, check);
      if (!hit) break;
      const sig = SIGNATURES[hit.kind];
      const start = hit.pos + sig.adjust;
      pos = hit.pos + 1;
      if (start < 0) continue;
      const head = await src.read(start, 16);
      if (!sig.valid(head)) continue;
      const r = await sig.finder(src, start, Math.min(total, start + sig.maxSize), check);
      if (!r || r.end - start < sig.minSize) {
        skipped++;
        continue;
      }
      const entry = {
        kind: hit.kind,
        ext: sig.ext,
        start,
        end: r.end,
        size: r.end - start,
        verified: r.verified,
        name: `${hit.kind}_${String(start).padStart(12, "0")}.${sig.ext}`,
      };
      found.push(entry);
      counts[hit.kind]++;
      if (!r.verified) unverified++;
      if (onFound) onFound(entry);
      pos = r.end;
    }
  } catch (e) {
    if (e instanceof Cancelled) cancelled = true;
    else throw e;
  }
  return { found, counts, unverified, skipped, cancelled };
}
