/** Pinned private operator bytes only. No ambient config or DTO selectors. */
import { createHash } from "node:crypto";
import { constants as C, openSync, closeSync, fstatSync, readFileSync, realpathSync } from "node:fs";
import { dirname, basename, isAbsolute, resolve, join, sep } from "node:path";
import { blockedEffect } from "./pilot-native-effect-protocol.mjs";

const digest = bytes => createHash("sha256").update(bytes).digest("hex");
const identity = stat => [stat.dev, stat.ino, stat.size, stat.mtimeNs, stat.ctimeNs].join(":");

function openDirectory(path) {
  let fd = openSync(sep, C.O_RDONLY | C.O_DIRECTORY | C.O_NOFOLLOW), current = sep;
  try {
    for (const name of path.slice(1).split(sep)) {
      const info = fstatSync(fd), sticky = info.uid === 0 && Boolean(info.mode & 0o1000) && current !== path;
      if (!info.isDirectory() || ![0, process.getuid()].includes(info.uid) ||
          (info.mode & 0o022 && !sticky)) throw blockedEffect();
      const next = openSync(process.platform === "linux" ? `/proc/self/fd/${fd}/${name}` : join(current, name),
        C.O_RDONLY | C.O_DIRECTORY | C.O_NOFOLLOW);
      closeSync(fd); fd = next; current = join(current, name);
    }
    const result = fd; fd = undefined; return result;
  } finally { if (fd !== undefined) closeSync(fd); }
}

export function openPilotFixedInput(pin) {
  let directory, fd;
  try {
    if (!pin || typeof pin.path !== "string" || !isAbsolute(pin.path) || resolve(pin.path) !== pin.path ||
        !/^[0-9a-f]{64}$/.test(pin.sha256) || realpathSync(pin.path) !== pin.path) throw blockedEffect();
    const parent = dirname(pin.path);
    directory = openDirectory(parent);
    const anchor = fstatSync(directory);
    if (!anchor.isDirectory() || anchor.uid !== process.getuid() || anchor.mode & 0o077 ||
        realpathSync(parent) !== parent) throw blockedEffect();
    fd = openSync(process.platform === "linux" ? `/proc/self/fd/${directory}/${basename(pin.path)}` :
      join(parent, basename(pin.path)), C.O_RDONLY | C.O_NOFOLLOW | C.O_NONBLOCK);
    const before = fstatSync(fd, { bigint: true });
    if (!before.isFile() || before.uid !== BigInt(process.getuid()) || before.mode & 0o077n ||
        before.nlink !== 1n || before.size < 1n || before.size > 1048576n) throw blockedEffect();
    const bytes = readFileSync(fd);
    if (identity(before) !== identity(fstatSync(fd, { bigint: true })) ||
        bytes.length !== Number(before.size) || digest(bytes) !== pin.sha256) throw blockedEffect();
    const result = Object.freeze({ fd, bytes: Buffer.from(bytes) });
    fd = undefined;
    return result;
  } catch { throw blockedEffect(); }
  finally { if (fd !== undefined) closeSync(fd); if (directory !== undefined) closeSync(directory); }
}
