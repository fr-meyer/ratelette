import assert from "node:assert/strict";
import { test } from "node:test";
import { createRatelettePilotClaim } from "../scripts/openclaw-whatsapp-pilot-adapter.mjs";

const route = { account_id: "example-account", agent_id: "example-agent", sender_e164: "+12025550113", receiver_e164: "+12025550111" };
const command = `APPROVE PILOT ${"a".repeat(64)} 2026-10-06 native-synthetic-1`;
function message() {
  const facts = Object.freeze({ schemaVersion: "whatsapp.inbound-approval/v1",
    messageId: "NATIVESYNTHETIC01", sentAt: 1790766000000, receivedAt: 1790766000100,
    fromMe: false, forwarded: false, plainText: true, singleton: true, text: command });
  return { admission: { accountId: "example-account", account: { enabled: true }, isSelfChat: false,
      conversation: { kind: "direct", id: route.sender_e164 }, sender: { id: route.sender_e164 },
      ingress: { admission: "dispatch", decision: "allow" }, senderAccess: { allowed: true } },
    event: { id: facts.messageId, timestamp: facts.sentAt, approval: facts },
    payload: { body: facts.text }, platform: { senderE164: route.sender_e164, selfE164: route.receiver_e164, fromMe: false } };
}
const resolved = { accountId: "example-account", agentId: "example-agent" };

test("awaited singleton claim emits immutable producer DTO and no channel send", async () => {
  const values = [];
  let release;
  const wait = new Promise(resolve => { release = resolve; });
  const claim = createRatelettePilotClaim({ route, enabled: true, dispatch: async value => { values.push(value); await wait; } });
  let completed = false;
  const pending = claim({ message: message(), route: resolved }).then(result => { completed = true; return result; });
  await Promise.resolve();
  assert.equal(completed, false);
  assert.equal(values.length, 1);
  assert.equal(Object.isFrozen(values[0]), true);
  assert.equal(values[0].received_at_ms, 1790766000100);
  assert.equal(values[0].schema_version, "ratelette.native_whatsapp_approval/v1");
  release();
  assert.equal((await pending).handled, true);
});

test("fixed disabled config and ordinary chat never enter dispatch", async () => {
  let calls = 0;
  const claim = createRatelettePilotClaim({ route, dispatch: async () => { calls++; } });
  assert.equal((await claim({ message: message(), route: resolved })).code, "pilot-runner-disabled");
  const ordinary = message(); ordinary.payload.body = "hello"; ordinary.event.approval = undefined;
  assert.equal((await claim({ message: ordinary, route: resolved })).handled, false);
  assert.equal(calls, 0);
});

test("native metadata uncertainty, route/ID changes, batch and enrichments are claimed but refused", async () => {
  let calls = 0;
  const claim = createRatelettePilotClaim({ route, enabled: true, dispatch: async () => { calls++; } });
  const changes = [
    value => { value.event.approval = undefined; },
    value => { value.event.approval = { ...value.event.approval, fromMe: null }; },
    value => { value.event.approval = { ...value.event.approval, forwarded: null }; },
    value => { value.event.approval = { ...value.event.approval, forwarded: true }; },
    value => { value.event.approval = { ...value.event.approval, receivedAt: null }; },
    value => { value.event.approval = { ...value.event.approval, plainText: false }; },
    value => { value.event.id = "different"; },
    value => { value.event.timestamp++; },
    value => { value.event.isBatched = true; },
    value => { value.payload.body += "\n"; },
    value => { value.payload.commandBody = "different"; },
    value => { value.quote = {}; },
    value => { value.payload.media = {}; },
    value => { value.platform.selfE164 = "me"; },
    value => { value.platform.fromMe = true; },
    value => { value.admission.accountId = "other"; },
    value => { value.admission.conversation.kind = "group"; },
    value => { value.admission.ingress.admission = "observe"; },
    value => { value.admission.senderAccess.allowed = false; },
  ];
  for (const change of changes) {
    const value = message(); change(value);
    assert.equal((await claim({ message: value, route: resolved })).code, "native-approval-metadata-blocked");
  }
  assert.equal((await claim({ message: message(), route: { ...resolved, agentId: "other" } })).code, "native-approval-metadata-blocked");
  assert.equal(calls, 0);
});

test("unresolved runner never leaks private error or falls through to the model", async () => {
  const claim = createRatelettePilotClaim({ route, enabled: true, dispatch: async () => { throw new Error("PRIVATE_FIXTURE_DETAIL"); } });
  const result = await claim({ message: message(), route: resolved });
  assert.equal(result.handled, true);
  assert.equal(result.code, "pilot-attempt-blocked-or-unresolved");
  assert.equal(JSON.stringify(result).includes("PRIVATE_FIXTURE_DETAIL"), false);
});

test("approval-like variants are claimed and refused with or without native metadata", async () => {
  let calls = 0;
  const claim = createRatelettePilotClaim({ route, enabled: true, dispatch: async () => { calls++; } });
  const variants = [
    command.toLowerCase(),
    ` ${command}`,
    `\n${command}`,
    `\u00a0${command}`,
    command.replace("APPROVE PILOT", "APPROVE\tPILOT"),
    command.replace("APPROVE PILOT", "APPROVE\nPILOT"),
    command.replace("APPROVE PILOT", "APPROVE  PILOT"),
    `${command}\n`,
    `${command} `,
    `${command}\u200b`,
    "APPROVE PILOT",
    "APPROVE PILOT invalid",
    "APPROVE PILOTgarbage",
    command.replace("a".repeat(64), "A".repeat(64)),
    command.replace("a".repeat(64), "a".repeat(63)),
    `${command} extra`,
  ];
  for (const text of variants) {
    for (const withFacts of [true, false]) {
      const value = message();
      value.payload.body = text;
      value.event.approval = withFacts ? { ...value.event.approval, text } : undefined;
      const result = await claim({ message: value, route: resolved });
      assert.equal(result.handled, true, JSON.stringify({ text, withFacts }));
      assert.equal(result.code, "native-approval-metadata-blocked");
    }
  }
  assert.equal(calls, 0);
});

test("raw approval witness claims a mismatched body while ordinary conversation stays unhandled", async () => {
  let calls = 0;
  const claim = createRatelettePilotClaim({ route, enabled: true, dispatch: async () => { calls++; } });
  const altered = message();
  altered.payload.body = "hello";
  altered.event.approval = { ...altered.event.approval, text: command.toLowerCase() };
  assert.equal((await claim({ message: altered, route: resolved })).handled, true);
  for (const text of ["hello", "Please approve a pilot plan", "Tell me about APPROVE PILOT", "APPROVE something else"]) {
    const ordinary = message();
    ordinary.event.approval = undefined;
    ordinary.payload.body = text;
    assert.equal((await claim({ message: ordinary, route: resolved })).handled, false);
  }
  assert.equal(calls, 0);
});
