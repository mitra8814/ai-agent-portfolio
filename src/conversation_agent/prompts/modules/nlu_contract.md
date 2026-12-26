Read the customer message and produce a structured reading of what they need.

Fill every field:
- intent: exactly one of greeting, product_question, price_inquiry, buy, objection, human_request, off_topic, unknown.
- confidence: a number from 0.0 to 1.0 describing how certain you are about the intent.
- entities: a JSON object of extracted item names, quantities or preferences; use an empty object when there are none.
- goal_hint: one short sentence describing what the customer wants right now.
- tone: one short word such as neutral, curious, frustrated or excited.
- urgency: one of low, normal, high.
- purchase_signal: a short phrase describing purchase intent, or an empty string when there is none.
- concern: one of price, availability, trust, timing, other, or an empty string when no concern is present.
- evidence: the shortest phrase from the customer message that supports your reading.

Base the reading only on the message and the context you were given. When the message is ambiguous or unrelated to the shop, use intent unknown with low confidence.
