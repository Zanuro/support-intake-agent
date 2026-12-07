# Human review

The hosted demo queues explicit requests for asynchronous human review. English, Spanish and Portuguese phrases expressing frustration trigger a localized offer. A request for a human is sufficient consent. Accepting an offer takes precedence over ticket confirmation.

Neon stores a review reference, a link to the structured event row and requested/resolved timestamps. The event and queue writes share a transaction. Retries preserve operator resolution. Deleting the parent at expiry deletes the queue entry. The operator reads the category and urgency from the structured archive. Customers retain the full record and can share it with a support contact. No email, transcript or description is sent to a support system.

The downloadable record uses schema version 2 for the new human_review close reason. Existing version 1 records remain readable. Local and browser-only sessions mark the record for manual sharing. The deployed archive returns a queue receipt only after a successful durable write.
