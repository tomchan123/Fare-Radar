# Home watch creation and airport lookup

Accepted 7 December 2026.

The home page offers a compact watch form for route, dates, adult count and cabin. It creates a watch through the existing authenticated API and opens the watch detail page. The full form receives the same trip as a draft for flexible dates, children and infants, fare filters, and alerts.

Serve airport search from the existing bundled catalogue. Index the names and cities from the pinned airport dataset against the same IATA codes the watch validator accepts. This keeps search local, avoids adding a geocoding service, and allows exact code matches alongside city and airport-name matches.

Send the watch validator’s date boundaries with the session. The calendar uses date-only UTC arithmetic for display and keyboard navigation, so selecting a travel day does not shift it with the browser timezone. The API still validates submitted dates.
