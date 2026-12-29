/** Native-owned source seam. Not registered or connected to an enabled worker. */
import { createHash } from "node:crypto";
import { isDeepStrictEqual } from "node:util";
import { readPilotRecord, writePilotRecord, submitPilotPost } from "./pilot-native-effect-io.mjs";
import { EFFECT_SCHEMA, assertNativeOwner, blockedEffect, parseEffectJson, recordBytes } from "./pilot-native-effect-protocol.mjs";

const digest = value => createHash("sha256").update(value).digest("hex");
const hash = value => typeof value === "string" && /^[0-9a-f]{64}$/.test(value);
const schema = name => `ratelette.${name}/v1`;
const equal = (a, b) => { if (!isDeepStrictEqual(a, b)) throw blockedEffect(); };
const exactKeys = (value, keys) => equal(Object.keys(value).sort(), keys.sort());
const exactTime = value => {
  if (typeof value !== "string" ||
      !/^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,6})?(?:Z|[+-][0-9]{2}:[0-9]{2})$/.test(value)) {
    throw blockedEffect();
  }
  const millis = Date.parse(value);
  if (!Number.isSafeInteger(millis)) throw blockedEffect();
  const fraction = /\.([0-9]{1,6})(?:Z|[+-][0-9]{2}:[0-9]{2})$/.exec(value)?.[1] ?? "";
  return BigInt(millis) * 1000n + BigInt(fraction.padEnd(6, "0").slice(3));
};

export function createPilotNativeEffectSession(configuration) {
  try { return createSession(configuration); }
  catch { throw blockedEffect(); }
}

function createSession({ roots, packetBytes, bodyBytes, messageId,
  credential, attemptId, executeCurrentEffect, signal }) {
  // All arguments are captured by the private native operator, never a DTO,
  // child frame, model tool, listener, CLI or environment selector.
  const packetRaw = Buffer.from(packetBytes), body = Buffer.from(bodyBytes);
  const packet = parseEffectJson(packetRaw), requestBody = parseEffectJson(body);
  if (packet.schema_version !== schema("pilot_decision_packet") || packet.mode !== "review-only" ||
      packet.decision !== "pending-separate-live-approval" ||
      ["writes_enabled", "provider_writes_enabled", "source_authentication_proven", "automatic_retry_allowed",
        "rollback_authorized", "live_pilot_complete", "automation_ready"].some(key => packet[key] !== false) ||
      !hash(packet.plan_hash) || !hash(packet.approval_entry_hash) || !hash(packet.request_hash) ||
      !/^[A-Za-z0-9][A-Za-z0-9_-]{0,95}$/.test(packet.execution_id) ||
      typeof messageId !== "string" || !/^[A-Za-z0-9][A-Za-z0-9._:-]{0,255}$/.test(messageId) ||
      typeof attemptId !== "string" || !/^[0-9a-f]{32}$/.test(attemptId) ||
      typeof executeCurrentEffect !== "function" || typeof credential !== "string" ||
      !credential || /[\r\n]/.test(credential) || packet.request?.method !== "POST" ||
      typeof packet.request.path !== "string" || !/^\/listings\/[A-Za-z0-9%._~-]+\/overrides$/.test(packet.request.path)) {
    throw blockedEffect();
  }
  equal(requestBody, packet.request.body);
  const wire = Buffer.concat([Buffer.from('{"body":'), body,
    Buffer.from(',"method":"POST","path":' + JSON.stringify(packet.request.path) + '}')]);
  if (digest(wire) !== packet.request_hash) throw blockedEffect();
  // Date.now has millisecond precision. Admit only a whole millisecond inside
  // the exact Python ISO window: ceil its fractional start and floor its end.
  const exactStart = exactTime(packet.window_start), exactEnd = exactTime(packet.window_end);
  if (exactEnd <= exactStart || exactEnd - exactStart > 600000000n) throw blockedEffect();
  const start = Number(exactStart / 1000n + (exactStart % 1000n > 0n ? 1n : 0n));
  const end = Number(exactEnd / 1000n - (exactEnd % 1000n < 0n ? 1n : 0n));
  if (end <= start) throw blockedEffect();
  const execution = packet.execution_id, plan = packet.plan_hash;
  const messageKey = digest(Buffer.from(JSON.stringify({ channel: "whatsapp", message_id: messageId })));
  const approvalName = `approval_${messageKey}.json`;
  const approvalNames = [approvalName, `before_${messageKey}.json`, `binding_${messageKey}.json`];
  const journalNames = [`execution_${execution}.json`, `plan_${plan}.json`, `dispatch_${execution}.json`, `receipt_${execution}.json`];
  const archiveNames = [`after_attempt_${execution}.json`, `archive_${execution}.json`];
  const committed = new Map();
  let sequence = 0, closed = false, busy = false, attempted = false, approvalHash, intentHash, observedStatus;
  const httpLifetime = new AbortController();
  const abortHttp = () => httpLifetime.abort();
  signal?.addEventListener("abort", abortHttp, { once: true });
  if (signal?.aborted) abortHttp();
  const close = () => { closed = true; abortHttp(); signal?.removeEventListener("abort", abortHttp); };
  const assertWindow = () => {
    const now = Date.now();
    if (closed || signal?.aborted || !Number.isSafeInteger(now) || !(start <= now && now < end)) throw blockedEffect();
  };
  const remembered = (role, name) => {
    const key = `${role}:${name}`, bytes = committed.get(key);
    if (!bytes || !readPilotRecord(roots, role, name).equals(bytes)) throw blockedEffect();
    return parseEffectJson(bytes);
  };
  const validateWrite = (frame, bytes) => {
    const value = parseEffectJson(bytes), name = frame.name, role = frame.role;
    if (committed.has(`${role}:${name}`)) throw blockedEffect();
    if (role === "approvals" && approvalNames.includes(name)) {
      if (value.schema_version !== schema("pilot_live_approval")) throw blockedEffect();
      if (name === approvalName) {
        if (committed.size) throw blockedEffect();
        equal({ packet_hash: value.packet_hash, plan_hash: value.plan_hash, entry_hash: value.entry_hash,
          request_hash: value.request_hash, execution_id: value.execution_id, stay_date: value.stay_date,
          route: value.route, message_id: value.message_id, message_key: value.message_key,
          window_start: value.window_start, window_end: value.window_end, kind: value.kind },
        { packet_hash: digest(packetRaw), plan_hash: plan, entry_hash: packet.approval_entry_hash,
          request_hash: packet.request_hash, execution_id: execution, stay_date: packet.scope.stay_date,
          route: packet.owner_approval_route, message_id: messageId, message_key: messageKey,
          window_start: packet.window_start, window_end: packet.window_end, kind: "consumed-one-attempt" });
        for (const key of ["sent_at", "received_at", "consumed_at"]) {
          const stamp = exactTime(value[key]);
          if (stamp < exactStart || stamp >= exactEnd) throw blockedEffect();
        }
        if (exactTime(value.sent_at) > exactTime(value.received_at) ||
            exactTime(value.received_at) > exactTime(value.consumed_at)) throw blockedEffect();
      } else {
        remembered("approvals", approvalName);
        if (value.approval_hash !== approvalHash || !hash(value.collection_hash)) throw blockedEffect();
        if (name === approvalNames[1]) {
          if (value.kind !== "before" || committed.has(`journal:${journalNames[0]}`)) throw blockedEffect();
        } else {
          const before = remembered("approvals", approvalNames[1]);
          remembered("journal", journalNames[0]);
          remembered("journal", journalNames[1]);
          equal(value.handle, { execution_id: execution, plan_hash: plan, intent_hash: intentHash });
          if (value.kind !== "execution" || value.collection_hash !== before.collection_hash) throw blockedEffect();
        }
      }
    } else if (role === "journal" && journalNames.includes(name)) {
      if (value.schema_version !== schema("pilot_execution_journal")) throw blockedEffect();
      remembered("approvals", approvalNames[1]);
      if (name === journalNames[0]) {
        if (value.kind !== "index" || value.execution_id !== execution || value.plan_hash !== plan ||
            !hash(value.intent_hash)) throw blockedEffect();
      } else if (name === journalNames[1]) {
        const index = remembered("journal", journalNames[0]);
        if (value.kind !== "intent" || value.execution_id !== execution || value.plan_hash !== plan ||
            digest(bytes) !== index.intent_hash || value.scope?.request_hash !== packet.request_hash) throw blockedEffect();
        equal(value.request, packet.request);
      } else {
        remembered("journal", journalNames[1]);
        remembered("approvals", approvalNames[2]);
        if (value.execution_id !== execution || value.intent_hash !== intentHash ||
            value.provider_verification_required !== true) throw blockedEffect();
        if (name === journalNames[2]) {
          if (!["dispatch", "no-send-stop"].includes(value.kind) || attempted) throw blockedEffect();
        } else {
          const dispatch = remembered("journal", journalNames[2]);
          const outcome = value.outcome, status = value.http_status;
          const valid = outcome === "not-sent" ? dispatch.kind === "no-send-stop" && status === null :
            dispatch.kind === "dispatch" && attempted && (outcome === "unknown" ?
              status === null || status === observedStatus : status === observedStatus &&
              (outcome === "accepted" ? status >= 200 && status < 300 : outcome === "rejected" &&
                status >= 400 && status < 500 && ![408, 409, 429].includes(status)));
          if (value.kind !== "receipt" || !valid) throw blockedEffect();
        }
      }
    } else if (role === "archive" && archiveNames.includes(name)) {
      remembered("journal", journalNames[3]);
      const record = name === archiveNames[1] ? value.record : value;
      if (record?.schema_version !== "ratelette.pilot_evidence_archive/v2" ||
          record.execution_id !== execution || record.plan_hash !== plan || record.intent_hash !== intentHash) throw blockedEffect();
      if (name === archiveNames[1]) remembered("archive", archiveNames[0]);
    } else throw blockedEffect();
    return value;
  };
  const guarded = async effect => {
    let performed = false;
    await executeCurrentEffect(assertCurrent => {
      if (performed || typeof assertCurrent !== "function") throw blockedEffect();
      const guard = () => { assertNativeOwner(assertCurrent); assertWindow(); };
      guard();
      effect(guard);
      performed = true;
    });
    if (!performed) throw blockedEffect();
  };
  const accept = async bytes => {
    try {
      if (closed || busy || sequence >= 128) throw blockedEffect();
      busy = true;
      const frame = parseEffectJson(bytes);
      const extras = frame.operation === "observe" ? [] : frame.operation === "write-new" ? ["role", "name", "data"] :
        frame.operation === "post" ? ["path", "data"] : null;
      if (!extras) throw blockedEffect();
      exactKeys(frame, ["schema_version", "kind", "attempt_id", "sequence", "operation", ...extras]);
      if (frame.schema_version !== EFFECT_SCHEMA || frame.kind !== "effect-request" ||
          frame.attempt_id !== attemptId || !Number.isInteger(frame.sequence) || frame.sequence !== ++sequence) throw blockedEffect();
      let status = null;
      if (frame.operation === "observe") await guarded(() => {});
      else if (frame.operation === "write-new") {
        const data = recordBytes(frame.data);
        await guarded(assertCurrent => {
          const value = validateWrite(frame, data);
          assertCurrent();
          writePilotRecord(roots, frame.role, frame.name, data, assertCurrent);
          committed.set(`${frame.role}:${frame.name}`, data);
          if (frame.name === approvalName) approvalHash = digest(data);
          if (frame.name === journalNames[0]) intentHash = value.intent_hash;
        });
      } else {
        if (attempted || frame.path !== packet.request.path || !recordBytes(frame.data).equals(body)) throw blockedEffect();
        let response;
        try {
          await guarded(assertCurrent => {
            for (const name of approvalNames) remembered("approvals", name);
            for (const name of journalNames.slice(0, 3)) remembered("journal", name);
            if (remembered("journal", journalNames[2]).kind !== "dispatch") throw blockedEffect();
            attempted = true;
            assertCurrent();
            response = submitPilotPost({ path: packet.request.path, bytes: body, credential, assertCurrent,
              signal: httpLifetime.signal });
            // Own settlement immediately, including owner rejection after the
            // callback has already initiated HTTP. Never lose this resource.
            void response.catch(() => {});
          });
        } catch {
          close();
          if (response) await Promise.allSettled([response]);
          throw blockedEffect();
        }
        status = await response;
        if (!Number.isInteger(status) || status < 100 || status > 599) throw blockedEffect();
        observedStatus = status;
      }
      return Object.freeze({ schema_version: EFFECT_SCHEMA, kind: "effect-result", attempt_id: attemptId,
        sequence, status: "committed", http_status: status });
    } catch { close(); throw blockedEffect(); }
    finally { busy = false; }
  };
  return Object.freeze({ accept, close, runtime_enabled: false });
}
