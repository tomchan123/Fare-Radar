# Resend as an optional live email transport

Use Resend’s HTTPS email API as a selectable transport for the existing leased notification outbox. The worker submits the same text content used by SMTP. The API must return a message ID before the outbox records acceptance. The response body and credentials stay out of delivery errors. [Resend Send Email API](https://resend.com/docs/api-reference/emails/send-email)

Derive a stable Resend idempotency key from the outbox delivery key and the alert creation time. Keep the original SMTP Message-ID path. The outbox expires alerts after 24 hours, which fits Resend’s idempotency window. Transient failures use existing outbox retries and respect Retry-After for rate limits. [Resend idempotency keys](https://resend.com/docs/dashboard/emails/idempotency-keys)

The live wizard includes a separate Compose override when the mounted Resend key is present. This keeps credentials scoped to the worker and leaves the demo on local SMTP. A second check prevents synthetic outbox records from being sent through Resend.
