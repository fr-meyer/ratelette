/** Fixed operator bootstrap proposal. No listener, tool or enabled runner binding. */
import { spawn } from "node:child_process";
import { createHash } from "node:crypto";
import { lstatSync, readFileSync, readdirSync, realpathSync } from "node:fs";
import { dirname, isAbsolute, join, relative, resolve, sep } from "node:path";
import { createRatelettePilotProcessDispatch } from "./openclaw-whatsapp-pilot-bridge.mjs";

const refused = () => new Error("pilot-native-bootstrap-blocked");
const digest = bytes => createHash("sha256").update(bytes).digest("hex");
const hash = value => typeof value === "string" && /^[0-9a-f]{64}$/.test(value);
const pinnedFile = pin => {
  if (!pin || !isAbsolute(pin.path) || !hash(pin.sha256)) throw refused();
  const stat = lstatSync(pin.path);
  if (!stat.isFile() || realpathSync(pin.path) !== pin.path ||
      digest(readFileSync(pin.path)) !== pin.sha256) throw refused();
};
const sourceDigest = root => {
  if (!lstatSync(root).isDirectory() || realpathSync(root) !== root) throw refused();
  const files = [];
  const visit = directory => {
    for (const name of readdirSync(directory).sort()) {
      // Python can execute a stale cache or native extension instead of pinned
      // source. The isolated probe admits a source-only package, including all
      // imported modules, rather than ignoring executable cache artifacts.
      if (name === "__pycache__") throw refused();
      const path = join(directory, name);
      const stat = lstatSync(path);
      if (stat.isSymbolicLink()) throw refused();
      if (stat.isDirectory()) visit(path);
      else if (stat.isFile() && name.endsWith(".py")) {
        files.push([relative(root, path), digest(readFileSync(path))]);
      } else throw refused();
    }
  };
  visit(root);
  if (!files.length) throw refused();
  files.sort((a, b) => a[0] < b[0] ? -1 : a[0] > b[0] ? 1 : 0);
  return digest(JSON.stringify(files));
};

export function createRatelettePilotDisabledBootstrap(configuration) {
  // Copy before any message arrives. These paths/hashes are operator inputs,
  // never DTO fields or ambient environment selectors. No credentials are
  // copied into argv/env or returned to the native claim.
  const fixed = structuredClone(configuration);
  if (fixed?.enabled !== false) throw refused();
  const verifyFixedInputs = () => {
    try {
      if (!fixed || fixed.enabled !== false || !isAbsolute(fixed.sourceRoot) ||
          resolve(fixed.sourceRoot) !== fixed.sourceRoot || !hash(fixed.sourceSha256) ||
          !Array.isArray(fixed.privateInputs) || !fixed.privateInputs.length ||
          !Array.isArray(fixed.roots) || fixed.roots.length !== 3 ||
          fixed.roots.some(path => typeof path !== "string" || !isAbsolute(path) || resolve(path) !== path) ||
          fixed.roots.some((a, i) => fixed.roots.some((b, j) => i !== j &&
            (a === b || a.startsWith(b + sep))))) throw refused();
      pinnedFile(fixed.python);
      const rootStat = lstatSync(fixed.sourceRoot);
      if (!rootStat.isDirectory() || realpathSync(fixed.sourceRoot) !== fixed.sourceRoot ||
          JSON.stringify(readdirSync(fixed.sourceRoot)) !== '["ratelette"]' ||
          sourceDigest(join(fixed.sourceRoot, "ratelette")) !== fixed.sourceSha256) throw refused();
      for (const pin of fixed.privateInputs) pinnedFile(pin);
      for (const root of fixed.roots) {
        if (!lstatSync(root).isDirectory() || realpathSync(root) !== root) throw refused();
      }
      return Object.freeze({ verified: true, runtime_enabled: false });
    } catch {
      throw refused();
    }
  };
  const launchDisabledWorker = () => {
    verifyFixedInputs();
    // -I/-S/-B excludes ambient import configuration, site packages and bytecode
    // writes. Only reviewed stdlib/package source is loaded. Fresh child each
    // call, private pipes, no shell, no inherited credentials or network hook.
    const code = "import sys;sys.path.insert(0,sys.argv[1]);" +
      "from ratelette.pilot_native_bootstrap import serve_disabled_worker;" +
      "serve_disabled_worker()";
    return spawn(fixed.python.path, ["-I", "-S", "-B", "-c", code, fixed.sourceRoot], {
      cwd: fixed.sourceRoot,
      env: { PATH: dirname(fixed.python.path), LANG: "C.UTF-8" },
      stdio: ["pipe", "pipe", "pipe"], shell: false,
    });
  };
  const dispatch = createRatelettePilotProcessDispatch({
    enabled: false, launchWorker: launchDisabledWorker, readNativeAuthority: async () => false,
  });
  // The launch method is an operator-owned disabled-worker probe, not an
  // enabled dispatch callback. It cannot load private inputs or mutate roots.
  // A real runner binding still needs current owner authority for Python's
  // consumption/reservation, not a queued parent True or fake owner file.
  return Object.freeze({ dispatch, verifyFixedInputs, launchDisabledWorker, runtime_enabled: false });
}
