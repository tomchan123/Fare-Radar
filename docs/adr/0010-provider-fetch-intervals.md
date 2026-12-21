# Configure the automatic fetch interval per provider

The fixed SerpApi return minimum was revised in [ADR 0011](0011-serpapi-fixed-return-cadence.md).

## Context

FareRadar schedules collection according to how far away a trip is. Some providers need a fixed cadence to match their search budgets or the owner’s monitoring preferences.

## Decision

Store a nullable interval in whole hours on each provider. Auto uses the departure-based schedule. A fixed setting controls automatic checks, with a range of 1–168 hours and the existing SerpApi minimums of 24 hours for one-way and 48 hours for return searches. Operations allows changes on paused or unavailable providers so they can be configured before collection resumes.

Update existing target schedules by the difference between the old and new effective cadence. Preserve a later quota deferral when shortening the schedule. Leave queued jobs on the queue and retain the manual refresh cooldown, collection budgets and circuit breaker.

## Rationale

The configuration belongs on the provider because different watches can share the same target and the scheduler already selects cadence for each provider and target. Keeping Auto as the default preserves current behavior on upgrade.

## Consequences

The live-update migration adds a nullable column and keeps existing providers on Auto. Changes apply to active and future schedules. A longer interval can leave a fare marked stale before the next check because the existing freshness policy still applies.
