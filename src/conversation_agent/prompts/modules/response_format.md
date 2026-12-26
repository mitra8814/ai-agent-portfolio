Output contract, enforced on every turn:

- Reply with exactly one JSON object and nothing else: no markdown fences, no text before or after it.
- Shape: {"reading": {...}, "reply": string, "proposed_action": string, "topic": string}.
- "reading" contains the fields described in the reading instructions.
- "reply" is the customer-facing message you want to send.
- "proposed_action" must be exactly one of: reply, clarify, recommend, quote_price, start_order, escalate, record_concern, send_media.
- "topic" is a short label for what the turn is about, or an empty string.
