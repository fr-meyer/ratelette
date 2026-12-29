/** Trusted existing-monitor integration. No listener, agent tool or sends.
 * dispatch is bound by the reviewed operator entrypoint, never message input.
 */
const approvalIntent = /^\s*APPROVE\s+PILOT/i;
const exactCommand = /^APPROVE PILOT [0-9a-f]{64} [0-9]{4}-[0-9]{2}-[0-9]{2} [A-Za-z0-9][A-Za-z0-9_-]{0,95}$/;

export function createRatelettePilotClaim({ route, dispatch, enabled = false }) {
  const fixed = Object.freeze({ ...route });
  if (typeof enabled !== "boolean" || typeof dispatch !== "function" ||
      Object.keys(fixed).length !== 4 ||
      ["account_id", "agent_id", "sender_e164", "receiver_e164"].some(key => typeof fixed[key] !== "string") ||
      !/^[A-Za-z0-9][A-Za-z0-9_-]{0,95}$/.test(fixed.account_id ?? "") ||
      !/^[A-Za-z0-9][A-Za-z0-9_-]{0,95}$/.test(fixed.agent_id ?? "") ||
      !/^\+[1-9][0-9]{7,14}$/.test(fixed.sender_e164 ?? "") ||
      !/^\+[1-9][0-9]{7,14}$/.test(fixed.receiver_e164 ?? "") ||
      fixed.sender_e164 === fixed.receiver_e164) {
    throw new Error("native-approval-configuration-blocked");
  }
  return async ({ message, route: resolved }) => {
    const facts = message?.event?.approval;
    const body = message?.payload?.body;
    // Broad intent owns refusals; command bytes are never normalized for use.
    if (![body, facts?.text].some(text => typeof text === "string" && approvalIntent.test(text))) {
      return { handled: false };
    }
    const reject = code => ({ handled: true, code });
    // JavaScript $ also matches before a final newline. The trim comparison
    // refuses that suffix as well as aliases; Python still checks exact packet
    // hash/date/execution identity against the operator's fixed decision.
    if (typeof facts?.text !== "string" || facts.text !== facts.text.trim() ||
        !exactCommand.test(facts.text)) {
      return reject("native-approval-metadata-blocked");
    }
    const admission = message.admission;
    const platform = message.platform;
    if (!facts || facts.schemaVersion !== "whatsapp.inbound-approval/v1" ||
        facts.singleton !== true || facts.plainText !== true ||
        facts.fromMe !== false || facts.forwarded !== false ||
        message.event.isBatched === true || facts.messageId !== message.event.id ||
        typeof facts.messageId !== "string" || !/^[A-Za-z0-9][A-Za-z0-9._:-]{0,255}$/.test(facts.messageId) ||
        !Number.isSafeInteger(facts.sentAt) || !Number.isSafeInteger(facts.receivedAt) ||
        facts.sentAt <= 0 || facts.receivedAt < facts.sentAt ||
        facts.sentAt !== message.event.timestamp || typeof facts.text !== "string" ||
        facts.text !== body || (message.payload.commandBody != null && message.payload.commandBody !== facts.text) ||
        message.quote != null || message.payload.media != null || message.payload.location != null ||
        message.payload.channelStructuredContext?.length ||
        admission?.ingress?.admission !== "dispatch" || admission?.ingress?.decision !== "allow" ||
        admission?.senderAccess?.allowed !== true || admission?.conversation?.kind !== "direct" ||
        admission?.account?.enabled !== true || admission?.isSelfChat !== false ||
        admission.accountId !== fixed.account_id || resolved?.accountId !== fixed.account_id ||
        resolved?.agentId !== fixed.agent_id || platform?.senderE164 !== fixed.sender_e164 ||
        platform?.selfE164 !== fixed.receiver_e164 || platform?.fromMe !== false ||
        message.group != null ||
        admission.conversation.id !== fixed.sender_e164 || admission.sender?.id !== fixed.sender_e164) {
      return reject("native-approval-metadata-blocked");
    }
    if (!enabled) return reject("pilot-runner-disabled");
    const payload = Object.freeze({
      schema_version: "ratelette.native_whatsapp_approval/v1",
      message_id: facts.messageId, account_id: fixed.account_id, agent_id: fixed.agent_id,
      sender_e164: fixed.sender_e164, receiver_e164: fixed.receiver_e164,
      chat_sender_e164: admission.conversation.id, chat_kind: "direct",
      from_me: false, forwarded: false, sent_at_ms: facts.sentAt,
      received_at_ms: facts.receivedAt, text: facts.text, singleton: true, plain_text: true,
    });
    try {
      await dispatch(payload);
      return { handled: true, code: "pilot-attempt-recorded-manual-review" };
    } catch {
      // Never fall through to an LLM, auto-retry, or disclose private errors.
      return reject("pilot-attempt-blocked-or-unresolved");
    }
  };
}

/** Pass only the capability minted by the existing native claim callsite.
 * No DTO field can synthesize an owner assertion or an enablement selector.
 */
export function createRatelettePilotEffectClaim({ route, dispatch, enabled = false }) {
  const fixed = Object.freeze({ ...route });
  // Preserve ordinary-message behavior and metadata refusal before any worker.
  createRatelettePilotClaim({ route: fixed, dispatch, enabled });
  return async input => {
    const executeCurrentEffect = input?.executeCurrentEffect;
    const claim = createRatelettePilotClaim({ route: fixed, enabled, dispatch: async payload => {
      if (typeof executeCurrentEffect !== "function") throw new Error("native-effect-owner-required");
      await dispatch(payload, Object.freeze({ executeCurrentEffect }));
    } });
    return claim(input);
  };
}
