# Derive flight-level price history from fare observations

## Context

Matching offers listed individual seller quotes, and the price history chart showed one minimum per search. A traveller needs to compare flight itineraries across sellers and see how their fares and airline prices have changed.

## Decision

- Group current quotes by the ordered legs and segments, using marketing carrier, normalised flight number, airports and UTC departure and arrival times. Keep a quote separate when its flight identifier is incomplete. An outbound-only quote also retains its requested return date as part of the grouping key.
- Show the cheapest quote at the best available freshness and quote quality. Keep the other matching quotes accessible in the row.
- Use matching non-indicative observations in the watch currency for record lows and price history. Use the owner’s time zone for daily buckets. The seven-day sparklines and volatility use daily lows. Report volatility as the sample standard deviation of consecutive-day log returns and leave it blank until there are at least two returns.
- Attribute a complete fare to the marketing carrier of its first outbound segment. Plot outbound-only prices in a distinct series. Show supplied carrier names when available and fall back to carrier codes. Use the Google Flights logo directory with a local code badge when the image is unavailable. [SerpApi Google Flights results](https://serpapi.com/google-flights-results)

## Rationale

Segment-level identity distinguishes itineraries that share the same outbound date, flight number or endpoints. Daily lows match the price a traveller could have seen on that day and avoid overrepresenting frequent collection or multiple sellers. Log returns express volatility proportionally across fare levels. Missing days provide no daily return.

## Consequences

The same calculations can read existing observations on the current schema. New provider airline names are optional segment metadata in the existing JSON. Historical summaries are derived on demand for the watch page and stream observations from PostgreSQL. Their cost grows with the retained history for that watch.
