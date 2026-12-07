# PostgreSQL queue and transaction boundaries

Accepted 7 December 2026.

Use PostgreSQL for watches, observations, alerts and jobs. The pinned Procrastinate version supports external connections for transactional job deferral. FareRadar uses a dedicated synchronous connector for deferral within application transactions and a separate asynchronous connector for consuming jobs and reading worker heartbeats. Keeping these connector instances separate avoids the asynchronous worker pool selecting an asynchronous cursor for a synchronous database transaction. [Procrastinate external connections](https://procrastinate.readthedocs.io/en/stable/howto/production/external_connection.html)

The scheduler serialises short dispatch and budget transactions with a PostgreSQL advisory lock. Work is keyed by canonical target and provider. Target state and deferral commit together. Collection checks job ownership, records an attempt, releases database locks, calls the provider and commits results with a new evaluation job. A recovery tick retries stale worker claims. A committed successful attempt prevents another collection on the same job. An interrupted attempt remains visible as cancelled and a retry receives a new attempt timestamp. [Procrastinate stalled-job recovery](https://procrastinate.readthedocs.io/en/main/howto/production/retry_stalled_jobs.html)

Alert evaluation locks watches and ignores runs started before their revision. Email delivery has a separate leased outbox and records acceptance by the SMTP relay. A process crash after SMTP accepts the message can cause a duplicate. A stable Message-ID and a bounded retry window give operators a consistent reference.

Use one initial versioned schema for the application and a pinned Procrastinate schema. Review queue schema upgrades as part of dependency updates. JSONB stores itineraries as ordered legs and segments and retains each segment’s offset and timezone. This keeps inserts and reads small while the demo workload does not need independent segment queries. Storage uses integer minor units with currency-specific formatting.
