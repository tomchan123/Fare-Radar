# Google Flights through SerpApi

Accepted 7 December 2026.

Use SerpApi’s documented HTTPS interface for Google Flights quotes. The versioned mapper uses the returned flight number’s carrier code and airport timezone data, and leaves seller, fees, baggage and operating carrier unknown when the response provides no verified value. Return queries usually supply only the outbound leg. One manual refresh may use a separately reserved token call to resolve one outbound option. Remaining coverage stays partial. [SerpApi Google Flights documentation](https://serpapi.com/google-flights-api)

Use the JSON contract with a local HTTP transport in fixture mode. This mode shares the search queue, normalisation, deduplication and history interfaces with the real adapter. Live operation requires a separate real-mode database and an API key for an active zero-cost account. The worker checks eligibility through the Account API before requesting fares. The worker alone receives the API key. The configured endpoint is fixed and redirects and environment proxies are disabled.

Use the account provider’s reported renewal date. Serialize live search jobs and reserve attempts in a separate PostgreSQL transaction before sending them. Reserve 50 of the maximum 250 monthly attempts for manual checks and allow at most ten per rolling hour. Cache hits and uncertain searches count conservatively against the local attempt budget. Keep contextual price statistics separate from observations. Deduplicate on search-response provenance and exclude unverified or cached offers from alerts. [Account API](https://serpapi.com/account-api) · [Pricing](https://serpapi.com/pricing)
