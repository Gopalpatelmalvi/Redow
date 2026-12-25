// Redow web: talks to the phone over WebUSB using the ADB protocol (open-source @yume-chan libraries).
// The browser-only parts live here; the rules live in logic.js so they can be tested without a phone.
import { Adb, AdbDaemonTransport, AdbSignatureAuthenticator, AdbPublicKeyAuthenticator } from "@yume-chan/adb";
import { AdbDaemonWebUsbDeviceManager, AdbDaemonWebUsbDevice } from "@yume-chan/adb-daemon-webusb";
import { SYNC_CHUNK, scanPhone, parseSize, shq } from "./logic.js";

export const MAX_DOWNLOAD_BYTES = 2 * 1024 * 1024 * 1024; // 2 GB per file, a browser limit in practice

export const STATE = {
  UNSUPPORTED: "unsupported", // browser or page cannot use WebUSB
  DISCONNECTED: "disconnected",
  NEEDS_ALLOW: "needs-allow", // phone is showing (or should show) the Allow USB debugging prompt
  CONNECTING: "connecting",
  CONNECTED: "connected",
  BUSY: "busy", // another program (usually adb.exe) holds the USB interface
  ERROR: "error",
};

// ---------- browser checks ----------

/** True when this page may use WebUSB. Sandboxed frames without allow="usb" fail here. */
export function webUsbStatus() {
  if (typeof navigator === "undefined" || !navigator.usb) {
    return { ok: false, reason: "browser" };
  }
  try {
    const fp = typeof document !== "undefined" ? document.featurePolicy : undefined;
    if (fp && typeof fp.allowsFeature === "function" && !fp.allowsFeature("usb")) {
      return { ok: false, reason: "frame" };
    }
  } catch {
    // some browsers do not expose featurePolicy; navigator.usb is the real test
  }
  return { ok: true, reason: "" };
}

export function isSecureOrigin() {
  return typeof globalThis.isSecureContext === "boolean" ? globalThis.isSecureContext : true;
}

// ---------- key store ----------

// One RSA key per page session, kept in memory only. Storage is blocked in the Hyv viewer, and a reload
// makes a new key, so the phone may ask Allow again. The UI says so.
const sessionKeys = [];
const KEY_NAME = "Redow-web";

export const memoryCredentialStore = {
  async generateKey() {
    const pair = await crypto.subtle.generateKey(
      {
        name: "RSASSA-PKCS1-v1_5",
        modulusLength: 2048,
        publicExponent: new Uint8Array([0x01, 0x00, 0x01]),
        hash: "SHA-1",
      },
      true,
      ["sign", "verify"],
    );
    const buffer = new Uint8Array(await crypto.subtle.exportKey("pkcs8", pair.privateKey));
    const key = { buffer, name: KEY_NAME };
    sessionKeys.length = 0;
    sessionKeys.push(key);
    return key;
  },
  *iterateKeys() {
    yield* sessionKeys;
  },
};

// ---------- connection ----------

/**
 * Wraps the public-key step: the phone only shows its prompt once our public key arrives, so this is
 * the moment to tell the user "Allow dabao on the phone".
 */
function publicKeyStep(onStart) {
  return async function* (store, getNextRequest) {
    onStart();
    yield* AdbPublicKeyAuthenticator(store, getNextRequest);
  };
}

/**
 * Creates the controller. `onChange(snapshot)` runs on every state change.
 * Methods: connect() (needs a click), autoConnect() (reuses an allowed device), disconnect(), io().
 */
export function createController({ onChange = () => {} } = {}) {
  const snap = { state: STATE.DISCONNECTED, model: "", serial: "", note: "", error: "" };
  let adb = null;
  let device = null;
  let connecting = null;
  let usbListener = null;

  const set = (patch) => {
    Object.assign(snap, patch);
    onChange({ ...snap });
  };

  const status = webUsbStatus();
  if (!status.ok) {
    set({ state: STATE.UNSUPPORTED, note: status.reason });
  }

  async function openDevice(raw) {
    if (connecting) return connecting;
    connecting = (async () => {
      set({ state: STATE.CONNECTING, error: "", note: "" });
      try {
        const connection = await raw.connect();
        const transport = await AdbDaemonTransport.authenticate({
          serial: raw.serial,
          connection,
          credentialStore: memoryCredentialStore,
          authenticators: [
            AdbSignatureAuthenticator,
            publicKeyStep(() => set({ state: STATE.NEEDS_ALLOW, note: "Phone par 'Allow USB debugging' dabao, aur 'Always allow' pe tick karo." })),
          ],
        });
        const client = new Adb(transport);
        let model = "";
        try {
          model = (await client.getProp("ro.product.model")).trim();
        } catch {
          model = raw.name || "Android phone";
        }
        adb = client;
        device = raw;
        set({ state: STATE.CONNECTED, model, serial: raw.serial, note: "", error: "" });
        client.disconnected.then(() => {
          if (adb === client) {
            adb = null;
            set({ state: STATE.DISCONNECTED, model: "", note: "Phone ka connection toot gaya. Cable check karke phir connect karo." });
          }
        }, () => {});
        return true;
      } catch (err) {
        const busy = typeof AdbDaemonWebUsbDevice !== "undefined" && AdbDaemonWebUsbDevice.DeviceBusyError &&
          err instanceof AdbDaemonWebUsbDevice.DeviceBusyError;
        if (busy) {
          set({ state: STATE.BUSY, error: "USB kisi aur program ke paas hai (adb.exe?). Command prompt mein 'adb kill-server' chalao, phir dobara connect karo." });
        } else if (snap.state === STATE.NEEDS_ALLOW) {
          set({ state: STATE.NEEDS_ALLOW, error: "Phone ne Allow nahi kiya ya prompt band ho gaya. Phone unlock karke phir connect karo." });
        } else {
          set({ state: STATE.ERROR, error: "Phone se baat nahi ho paayi. Cable aur 'USB debugging' check karo." });
        }
        return false;
      } finally {
        connecting = null;
      }
    })();
    return connecting;
  }

  /** Must run from a click: WebUSB only opens its picker after a user gesture. */
  async function connect() {
    if (snap.state === STATE.UNSUPPORTED) return false;
    const mgr = AdbDaemonWebUsbDeviceManager.BROWSER;
    if (!mgr) {
      set({ state: STATE.UNSUPPORTED, note: "browser" });
      return false;
    }
    let raw;
    try {
      raw = await mgr.requestDevice();
    } catch {
      set({ state: STATE.DISCONNECTED, error: "Phone chuna nahi gaya. Dobara 'Phone connect karo' dabao." });
      return false;
    }
    if (!raw) {
      set({ state: STATE.DISCONNECTED, error: "" });
      return false;
    }
    return openDevice(raw);
  }

  /** Reconnects to a device the user already allowed. Never opens the picker. */
  async function autoConnect() {
    if (snap.state === STATE.UNSUPPORTED || adb) return false;
    const mgr = AdbDaemonWebUsbDeviceManager.BROWSER;
    if (!mgr) return false;
    try {
      const list = await mgr.getDevices();
      if (list.length === 1) return openDevice(list[0]);
      if (list.length > 1) {
        set({ state: STATE.DISCONNECTED, note: "Ek se zyada phone judey hain. Ek hi phone lagao." });
      }
    } catch {
      // nothing allowed yet; the badge stays disconnected
    }
    return false;
  }

  /** Watches plug and unplug so the badge follows the cable. Plugging in tries an allowed device. */
  function watchUsb() {
    if (usbListener || snap.state === STATE.UNSUPPORTED) return;
    usbListener = () => {
      if (!adb && !connecting) autoConnect();
    };
    navigator.usb.addEventListener("connect", usbListener);
  }

  async function disconnect() {
    const client = adb;
    adb = null;
    device = null;
    if (client) {
      try {
        await client.close?.();
      } catch {
        // already gone
      }
    }
    set({ state: snap.state === STATE.UNSUPPORTED ? STATE.UNSUPPORTED : STATE.DISCONNECTED, model: "", serial: "", note: "" });
  }

  /** The operations logic.js needs, bound to the connected phone. Throws if not connected. */
  function io() {
    if (!adb) throw new Error("Phone connected nahi hai.");
    const client = adb;
    return {
      run: (cmd) => client.subprocess.noneProtocol.spawnWaitText(cmd),
      push: async (remote, bytes) => {
        const sync = await client.sync();
        try {
          await sync.write({ filename: remote, file: byteStream(bytes), permission: 0o644, mtime: Math.floor(Date.now() / 1000) });
        } finally {
          await sync.dispose();
        }
      },
      pull: async (remote, expected, max = MAX_DOWNLOAD_BYTES) => {
        const sync = await client.sync();
        try {
          return await readAll(sync.read(remote), expected, max);
        } finally {
          await sync.dispose();
        }
      },
      scan: (opts) => scanPhone((cmd) => client.subprocess.noneProtocol.spawnWaitText(cmd), opts),
      statSize: async (remote) => parseSize(await client.subprocess.noneProtocol.spawnWaitText(`stat -c %s ${shq(remote)}`)),
    };
  }

  return { snap, connect, autoConnect, disconnect, io, watchUsb, get connected() { return !!adb; } };
}

// ---------- byte helpers ----------

export function byteStream(bytes) {
  let offset = 0;
  return new ReadableStream({
    pull(controller) {
      if (offset >= bytes.length) {
        controller.close();
        return;
      }
      const end = Math.min(bytes.length, offset + SYNC_CHUNK);
      controller.enqueue(bytes.subarray(offset, end));
      offset = end;
    },
  });
}

/** Reads a phone stream fully. Refuses past `max` bytes, or when the byte count disagrees with `expected`. */
export async function readAll(stream, expected, max = MAX_DOWNLOAD_BYTES) {
  const reader = stream.getReader();
  const parts = [];
  let total = 0;
  for (;;) {
    const { value, done } = await reader.read();
    if (done) break;
    total += value.length;
    if (total > max) {
      await reader.cancel();
      throw new Error("File bahut badi hai.");
    }
    parts.push(value);
  }
  if (expected != null && total !== expected) {
    throw new Error(`Phone se poori file nahi aayi (${total} / ${expected} bytes).`);
  }
  const out = new Uint8Array(total);
  let o = 0;
  for (const p of parts) {
    out.set(p, o);
    o += p.length;
  }
  return out;
}
