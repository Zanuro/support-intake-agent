# Hosted conversation storage

The case requires a full conversation record that a customer can download as JSON. The public demo also needs a durable history of how intake behaves when someone closes the browser before submitting. Generated text, summaries and descriptions can identify a customer even when dedicated contact fields are removed.

The hosted runner writes an allowlisted event projection to Neon after each turn. The projection preserves speaker order, accepted and rejected fields, normalized categories and urgency, and the final outcome. Its schema has no customer-controlled string field. A keyed digest of the conversation ID identifies the row. The browser retains the working record and can export it. New returning-customer notes in Postgres retain the ticket reference and category and omit the issue excerpt. Existing notes retain their original excerpts and ticket references.

The archive expires 90 days from the start of the conversation. Updates keep the original expiry. A daily, authenticated cleanup removes rows past their expiry. A session that predates the storage change retains its original behavior. The [running guide](../running.md#what-the-live-demo-stores) describes the configuration and data boundaries.
