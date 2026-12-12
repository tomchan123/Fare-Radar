# Configure Resend in the portal and email daily fare updates

## Context

Live email delivery needed a host-managed Resend key and a restart to rotate it. The previous digest could only send a fully verified fare, which excluded common Google Flights quotes with unverified fee coverage.

## Decision

Let the installation owner save, rotate, and disable Resend from Notifications. Save the sender and API key in a private file in the live secrets directory, with writes restricted to the API container and a read-only worker mount. Update the file atomically and return only the sender and configuration status to the browser. Keep server-configured Resend available when there is no web configuration. Preserve the original sender and transport of an in-flight delivery on retries.

Reuse the watch digest option for daily price emails. Queue one update per watch for the first eligible collection day in the owner’s time zone. Use a fresh matching quote, preferring a complete itinerary, and label outbound-only quotes and unverified fees. Keep the verified alert rules and their cooldown independent.

## Rationale

The dedicated mount keeps credentials out of API responses and PostgreSQL dumps. The worker can pick up a rotation without a rebuild. Daily price emails share a useful quoted price even when the provider cannot verify the total. They use the existing outbox and quiet hours.

## Consequences

Existing live installations need one normal live update to add the mount. A data migration is unnecessary. Back up web-managed credentials separately if they need to survive host loss. Daily price emails require opt-in per watch and depend on a fresh matching collection that day. A threshold alert can also send on the same day. Resend still requires a verified sending domain and a sending API key. [Resend API keys](https://resend.com/docs/dashboard/api-keys/introduction)
