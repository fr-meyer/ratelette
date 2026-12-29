import { NATIVE_PILOT_RUNTIME_ENABLED } from "./pilot-native-runtime.mjs";
/** Unregistered fixed starter source. Construction never activates a runner. */
import { spawn } from "node:child_process";
import { createHash } from "node:crypto";
import { closeSync } from "node:fs";
import { dirname } from "node:path";
import { isDeepStrictEqual } from "node:util";
import { createRatelettePilotDisabledBootstrap } from "./openclaw-whatsapp-pilot-bootstrap.mjs";
import { createRatelettePilotEffectClaim } from "./openclaw-whatsapp-pilot-adapter.mjs";
import { createPilotNativeEffectSession } from "./openclaw-whatsapp-pilot-effects.mjs";
import { openPilotRootDescriptors, pilotInheritedDescriptors, closePilotRootDescriptors } from "./pilot-native-effect-io.mjs";
import { openPilotFixedInput } from "./pilot-native-fixed-inputs.mjs";
import { runPilotNativeEffectWorker, capturePilotNativeEffectWorker,
  terminatePilotNativeEffectWorker, executePilotNativeStartup, START_SCHEMA } from "./openclaw-whatsapp-pilot-effect-worker.mjs";
import { blockedEffect, parseEffectJson, recordBytes } from "./pilot-native-effect-protocol.mjs";

export function createRatelettePilotFixedStarter(configuration) {
  const fixed = structuredClone(configuration);
  if (!fixed || typeof fixed.enabled !== "boolean" || (fixed.enabled && !NATIVE_PILOT_RUNTIME_ENABLED) || !fixed.route || !fixed.roots ||
      !fixed.operatorInput || !Array.isArray(fixed.fixedInputs) || !fixed.fixedInputs.length ||
      !Number.isSafeInteger(fixed.maxDurationMs) || fixed.maxDurationMs < 1 || fixed.maxDurationMs > 600000) throw blockedEffect();
  const probe = createRatelettePilotDisabledBootstrap({ enabled: false,
    python: fixed.python, sourceRoot: fixed.sourceRoot, sourceSha256: fixed.sourceSha256,
    privateInputs: [fixed.operatorInput, ...fixed.fixedInputs], roots: Object.values(fixed.roots) });
  let busy = false;
  const verifyFixedInputs = () => {
    probe.verifyFixedInputs();
    return Object.freeze({ verified: true, runtime_enabled: false });
  };
  const dispatch = async (payload, { executeCurrentEffect }) => {
    if (!fixed.enabled || busy || typeof executeCurrentEffect !== "function") throw blockedEffect();
    busy = true;
    let roots, operator, credential, nowistayCredential, worker, packetBytes, bodyBytes, key;
    const deadline = performance.now() + fixed.maxDurationMs;
    try {
      // The actual native owner scopes launch preparation; no cached Boolean,
      // packet DTO, signature, message field or environment value grants it.
      await executePilotNativeStartup({ executeCurrentEffect, maxDurationMs: fixed.maxDurationMs, effect: assertCurrent => {
        assertCurrent(); verifyFixedInputs();
        operator = openPilotFixedInput(fixed.operatorInput);
        const input = parseEffectJson(operator.bytes);
        if (Object.keys(input).sort().join() !== ["schema_version", "route", "roots", "packet", "body", "credential",
            "package", "safety", "evidence", "collector", "reason"].sort().join() ||
            input.schema_version !== START_SCHEMA || !isDeepStrictEqual(input.route, fixed.route) ||
            !isDeepStrictEqual(input.roots, fixed.roots) ||
            !fixed.fixedInputs.some(pin => isDeepStrictEqual(pin, input.credential))) throw blockedEffect();
        // REST collection uses the already pinned Python source/interpreter.
        // Its separate private input is data, never an invocation selector.
        const collector = input.collector;
        if (!collector || Object.keys(collector).sort().join() !== ["listing_id", "pms", "property_id",
            "currency", "timeout_seconds", "nowistay_credentials"].sort().join() ||
            !collector.nowistay_credentials || Object.keys(collector.nowistay_credentials).sort().join() !== "path,sha256" ||
            !fixed.fixedInputs.some(pin => isDeepStrictEqual(pin, collector.nowistay_credentials))) throw blockedEffect();
        packetBytes = recordBytes(input.packet); bodyBytes = recordBytes(input.body);
        const packet = parseEffectJson(packetBytes);
        if (["listing_id", "pms", "property_id", "currency"].some(name => collector[name] !== packet.scope?.[name])) throw blockedEffect();
        if (!isDeepStrictEqual(packet.owner_approval_route, {
          channel: "whatsapp", chat_kind: "direct", ...fixed.route }) ||
            Object.keys(fixed.route).some(name => payload[name] !== fixed.route[name])) throw blockedEffect();
        const packetHash = digest(packetBytes);
        if (payload.text !== `APPROVE PILOT ${packetHash} ${packet.scope.stay_date} ${packet.execution_id}`) throw blockedEffect();
        credential = openPilotFixedInput(input.credential);
        key = new TextDecoder("utf-8", { fatal: true }).decode(credential.bytes).trim();
        nowistayCredential = openPilotFixedInput(collector.nowistay_credentials);
        roots = openPilotRootDescriptors(fixed.roots);
        createPilotNativeEffectSession({ roots, packetBytes, bodyBytes, credential: key,
          messageId: payload.message_id, attemptId: "0".repeat(32), executeCurrentEffect }).close();
        const descriptors = pilotInheritedDescriptors(roots);
        assertCurrent();
        const code = "import sys;sys.path.insert(0,sys.argv[1]);" +
          "from ratelette.pilot_native_effect_worker import serve_operator_bound_worker;" +
          "serve_operator_bound_worker(sys.argv[2])";
        worker = spawn(fixed.python.path, ["-I", "-S", "-B", "-c", code, fixed.sourceRoot, fixed.operatorInput.sha256], {
          cwd: fixed.sourceRoot, env: { PATH: dirname(fixed.python.path), LANG: "C.UTF-8" }, shell: false,
          stdio: ["pipe", "pipe", "pipe", ...descriptors.flatMap(entry => [entry.directory, entry.lock]),
            operator.fd, credential.fd, nowistayCredential.fd],
        });
        capturePilotNativeEffectWorker(worker);
      } });
      if (!worker) throw blockedEffect();
      const remaining = Math.floor(deadline - performance.now());
      if (remaining < 1) throw blockedEffect();
      return await runPilotNativeEffectWorker({ worker, roots, packetBytes, bodyBytes,
        credential: key, payload, executeCurrentEffect, maxDurationMs: remaining });
    } catch { throw blockedEffect(); }
    finally {
      // Pump joins child closure and submitted effect settlement before these
      // shared descriptions close. No explicit unlock or record cleanup.
      if (worker) await terminatePilotNativeEffectWorker(worker);
      if (roots) closePilotRootDescriptors(roots);
      if (operator) closeSync(operator.fd);
      if (credential) closeSync(credential.fd);
      if (nowistayCredential) closeSync(nowistayCredential.fd);
      busy = false;
    }
  };
  const claim = createRatelettePilotEffectClaim({ route: fixed.route, dispatch, enabled: fixed.enabled });
  return Object.freeze({ claimInboundMessage: claim, verifyFixedInputs, runtime_enabled: false });
}

const digest = bytes => createHash("sha256").update(bytes).digest("hex");
