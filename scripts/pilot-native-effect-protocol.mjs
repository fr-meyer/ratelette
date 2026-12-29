/** Bounded private JSON framing, including duplicate-key refusal. */
import { types } from "node:util";

export const EFFECT_SCHEMA = "ratelette.native_pilot_effects/v1";
export const MAX_FRAME = 1500000;
export const blockedEffect = () => new Error("pilot-native-effect-blocked-or-unresolved");

// Only a synchronous, void-returning owner assertion can guard an effect.
// Reject a returned Promise immediately. Drain rejected Promises so that an
// invalid async assertion cannot also trigger an unhandled rejection.
export function assertNativeOwner(assertion) {
  if (typeof assertion !== "function") throw blockedEffect();
  const result = assertion();
  if (result === undefined) return;
  if (types.isPromise(result)) void Promise.prototype.then.call(result, undefined, () => {});
  throw blockedEffect();
}

export function parseEffectJson(bytes) {
  try { return parseJson(bytes); }
  catch { throw blockedEffect(); }
}

function parseJson(bytes) {
  if (!Buffer.isBuffer(bytes) || !bytes.length || bytes.length > MAX_FRAME) throw blockedEffect();
  const source = new TextDecoder("utf-8", { fatal: true }).decode(bytes);
  let at = 0;
  const white = () => { while (/\s/.test(source[at] ?? "") && at < source.length) at++; };
  const string = () => {
    const start = at++;
    while (at < source.length) {
      if (source[at] === "\\") { at += 2; continue; }
      if (source[at++] === '"') return JSON.parse(source.slice(start, at));
    }
    throw blockedEffect();
  };
  const value = depth => {
    if (depth > 64) throw blockedEffect();
    white();
    if (source[at] === '"') { string(); return; }
    if (source[at] === "{" || source[at] === "[") {
      const object = source[at++] === "{", end = object ? "}" : "]", keys = new Set();
      white();
      if (source[at] === end) { at++; return; }
      for (;;) {
        if (object) {
          white();
          if (source[at] !== '"') throw blockedEffect();
          const key = string();
          if (keys.has(key)) throw blockedEffect();
          keys.add(key);
          white();
          if (source[at++] !== ":") throw blockedEffect();
        }
        value(depth + 1);
        white();
        const delimiter = source[at++];
        if (delimiter === end) return;
        if (delimiter !== ",") throw blockedEffect();
      }
    }
    const match = /^(?:true|false|null|-?(?:0|[1-9][0-9]*)(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?)/.exec(source.slice(at));
    if (!match || (match[0][0] !== "t" && match[0][0] !== "f" && match[0] !== "null" &&
        !Number.isFinite(Number(match[0])))) throw blockedEffect();
    at += match[0].length;
  };
  value(0);
  white();
  if (at !== source.length) throw blockedEffect();
  return JSON.parse(source);
}

export function recordBytes(data) {
  if (typeof data !== "string" || !/^(?:[A-Za-z0-9+/]{4})*(?:[A-Za-z0-9+/]{2}==|[A-Za-z0-9+/]{3}=)?$/.test(data)) {
    throw blockedEffect();
  }
  const bytes = Buffer.from(data, "base64");
  if (!bytes.length || bytes.length > 1048576 || bytes.toString("base64") !== data) throw blockedEffect();
  return bytes;
}
