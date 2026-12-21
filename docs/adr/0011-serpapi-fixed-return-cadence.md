# Apply the fixed SerpApi interval to return searches

## Context

The 48-hour SerpApi return-trip floor introduced before configurable schedules also applied to fixed intervals. Operations accepted 24 hours while existing and new return targets continued to use 48 hours. Automatic return collection uses one upstream search, with the additional return-leg lookup reserved for manual refreshes.

## Decision

Use a 24-hour minimum for fixed SerpApi intervals for both one-way and return trips. Keep the 48-hour return cadence in Auto. On upgrade, align return targets still scheduled at the old 48-hour minimum with their saved fixed interval. Preserve explicit quota deferrals and queued jobs.

## Rationale

A saved interval is an explicit choice about monitoring frequency. Applying it to both trip types makes the control consistent. Quota enforcement continues to bound search usage across all targets.

## Consequences

Return targets can use up to twice as many scheduled credits at 24 hours as at 48 hours. A target can become due on the first scheduler tick after an upgrade. The rolling limits, monthly allocation, backoff, and jitter still apply.
