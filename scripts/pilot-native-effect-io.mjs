import { assertNativeOwner } from "./pilot-native-effect-protocol.mjs";
import { NATIVE_PILOT_RUNTIME_ENABLED } from "./pilot-native-runtime.mjs";
/** Private native effect primitives. No listener, bootstrap or provider tool. */
import {
  closeSync, constants as C, fsyncSync, fstatSync, lstatSync, openSync,
  readFileSync, realpathSync, writeSync,
} from "node:fs";
import { dirname, isAbsolute, join, resolve, sep } from "node:path";
import { request } from "node:https";

const blocked = () => new Error("pilot-native-effect-blocked-or-unresolved");
const owned = new WeakMap();
const roles = ["approvals", "journal", "archive"];
const identity = stat => `${stat.dev}:${stat.ino}`;
const uid = () => process.getuid();
const privateStat = (stat, directory = false) => {
  if (!(directory ? stat.isDirectory() : stat.isFile()) || stat.uid !== uid() ||
      stat.mode & 0o077 || (!directory && stat.nlink !== 1)) throw blocked();
};
const same = (a, b) => identity(a) === identity(b);
const fromDirectory = (fd, path, name) => process.platform === "linux" ?
  `/proc/self/fd/${fd}/${name}` : join(path, name);
const safeName = name => typeof name === "string" &&
  /^[a-z_]+[A-Za-z0-9_-]+\.json$/.test(name) && name.length <= 180;

// Linux opens every ancestor relative to the held preceding directory. The
// macOS branch only supports descriptor/locking rehearsals; effects refuse.
function openDirectory(path) {
  let fd = openSync(sep, C.O_RDONLY | C.O_DIRECTORY | C.O_NOFOLLOW);
  let current = sep;
  try {
    for (const name of path.slice(1).split(sep)) {
      const stat = fstatSync(fd);
      const sticky = stat.uid === 0 && Boolean(stat.mode & 0o1000) && current !== dirname(path);
      if (!stat.isDirectory() || ![0, uid()].includes(stat.uid) ||
          (stat.mode & 0o022 && !sticky)) throw blocked();
      const next = openSync(fromDirectory(fd, current, name),
        C.O_RDONLY | C.O_DIRECTORY | C.O_NOFOLLOW);
      closeSync(fd);
      fd = next;
      current = join(current, name);
    }
    const result = fd;
    fd = undefined;
    return result;
  } finally {
    if (fd !== undefined) closeSync(fd);
  }
}

export function openPilotRootDescriptors(paths) {
  const root = Object.freeze({});
  const entries = {};
  try {
    if (!paths || Object.keys(paths).sort().join() !== [...roles].sort().join()) throw blocked();
    for (const role of roles) {
      const path = paths[role];
      if (typeof path !== "string" || !isAbsolute(path) || resolve(path) !== path ||
          realpathSync(path) !== path || !lstatSync(path).isDirectory() ||
          roles.some(other => other !== role && (path === paths[other] ||
            path.startsWith(paths[other] + sep)))) throw blocked();
      const directory = openDirectory(path);
      entries[role] = { path, directory };
      privateStat(fstatSync(directory), true);
      const lock = openSync(fromDirectory(directory, path, ".lock"), C.O_RDWR | C.O_NOFOLLOW | C.O_NONBLOCK);
      entries[role].lock = lock;
      privateStat(fstatSync(lock));
      entries[role].directoryIdentity = identity(fstatSync(directory));
      entries[role].lockIdentity = identity(fstatSync(lock));
    }
    owned.set(root, { entries, closed: false });
    return root;
  } catch {
    for (const entry of Object.values(entries)) {
      for (const fd of [entry.lock, entry.directory]) if (fd !== undefined) closeSync(fd);
    }
    throw blocked();
  }
}

function current(root, role) {
  const state = owned.get(root);
  if (!state || state.closed || !roles.includes(role)) throw blocked();
  const entry = state.entries[role];
  const dirStat = fstatSync(entry.directory), lockStat = fstatSync(entry.lock);
  privateStat(dirStat, true);
  privateStat(lockStat);
  if (identity(dirStat) !== entry.directoryIdentity || identity(lockStat) !== entry.lockIdentity ||
      realpathSync(entry.path) !== entry.path || !same(lstatSync(entry.path), dirStat)) throw blocked();
  const fd = openSync(fromDirectory(entry.directory, entry.path, ".lock"), C.O_RDONLY | C.O_NOFOLLOW | C.O_NONBLOCK);
  try { if (!same(fstatSync(fd), lockStat)) throw blocked(); }
  finally { closeSync(fd); }
  return entry;
}

export function pilotInheritedDescriptors(root) {
  return Object.freeze(roles.map((role, index) => {
    const entry = current(root, role);
    return Object.freeze({ role, path: entry.path, directory: entry.directory, lock: entry.lock,
      childDirectory: 3 + index * 2, childLock: 4 + index * 2 });
  }));
}

export function closePilotRootDescriptors(root) {
  const state = owned.get(root);
  if (!state || state.closed) return;
  state.closed = true;
  // Caller must first join child and all submitted native effects. No LOCK_UN.
  for (const entry of Object.values(state.entries)) {
    closeSync(entry.lock);
    closeSync(entry.directory);
  }
}

export function readPilotRecord(root, role, name) {
  if (process.platform !== "linux" || !safeName(name)) throw blocked();
  const entry = current(root, role);
  const fd = openSync(fromDirectory(entry.directory, entry.path, name), C.O_RDONLY | C.O_NOFOLLOW | C.O_NONBLOCK);
  try {
    const stat = fstatSync(fd);
    privateStat(stat);
    if (stat.size < 1 || stat.size > 1048576) throw blocked();
    const bytes = readFileSync(fd);
    if (bytes.length !== stat.size) throw blocked();
    current(root, role);
    return bytes;
  } finally { closeSync(fd); }
}

export function writePilotRecord(root, role, name, bytes, assertCurrent) {
  if (process.platform !== "linux" || !safeName(name) || !Buffer.isBuffer(bytes) ||
      !bytes.length || bytes.length > 1048576) throw blocked();
  const entry = current(root, role);
  const target = fromDirectory(entry.directory, entry.path, name);
  let fd;
  try {
    assertNativeOwner(assertCurrent);
    fd = openSync(target, C.O_WRONLY | C.O_CREAT | C.O_EXCL | C.O_NOFOLLOW, 0o600);
    privateStat(fstatSync(fd));
    for (let offset = 0; offset < bytes.length;) {
      current(root, role);
      assertNativeOwner(assertCurrent);
      const written = writeSync(fd, bytes, offset, bytes.length - offset);
      if (written < 1) throw blocked();
      offset += written;
    }
    current(root, role);
    assertNativeOwner(assertCurrent);
    fsyncSync(fd);
    current(root, role);
    assertNativeOwner(assertCurrent);
    fsyncSync(entry.directory);
  } finally {
    // Preserve partial/uncertain records permanently; never unlink for replay.
    if (fd !== undefined) closeSync(fd);
  }
}

export function submitPilotPost({ path, bytes, credential, assertCurrent, signal }) {
  if (!NATIVE_PILOT_RUNTIME_ENABLED) throw blocked();
  if (!/^\/listings\/[A-Za-z0-9%._~-]+\/overrides$/.test(path) ||
      !Buffer.isBuffer(bytes) || !bytes.length || bytes.length > 1048576 ||
      typeof credential !== "string" || !credential || /[\r\n]/.test(credential)) throw blocked();
  let req, responseEnded = false, responseStatus, failure = false, timer;
  return new Promise((resolveResponse, rejectResponse) => {
    const cleanup = () => { clearTimeout(timer); signal?.removeEventListener("abort", fail); };
    const finish = () => {
      cleanup();
      if (failure || !responseEnded) rejectResponse(blocked());
      else resolveResponse(responseStatus);
    };
    const fail = () => {
      failure = true;
      if (req) req.destroy();
      else { cleanup(); rejectResponse(blocked()); }
    };
    try {
      // Headers, origin, TLS, timeout and body are private operator pins. No
      // proxy, redirect, child headers, retry or caller transport capability.
      assertNativeOwner(assertCurrent);
      if (signal?.aborted) throw blocked();
      req = request({ protocol: "https:", hostname: "api.pricelabs.co", port: 443,
        method: "POST", path: "/v1" + path, agent: false, timeout: 30000,
        headers: { Accept: "application/json", "Content-Type": "application/json",
          "User-Agent": "ratelette-pricelabs-writer/0.1", "X-API-Key": credential,
          "Content-Length": bytes.length } }, response => {
        response.on("error", fail);
        if (!Number.isInteger(response.statusCode) || response.statusCode < 100 ||
            response.statusCode > 599) return fail();
        responseStatus = response.statusCode;
        response.once("end", () => { responseEnded = true; });
        response.resume();
      });
      req.once("close", finish);
      req.on("error", fail);
      req.on("timeout", fail);
      signal?.addEventListener("abort", fail, { once: true });
      timer = setTimeout(fail, 30000);
      assertNativeOwner(assertCurrent);
      if (signal?.aborted) throw blocked();
      req.end(bytes);
    } catch { fail(); }
  });
}
