# Filter and paginate matching flights in the browser

## Context

Flexible watches can return enough itineraries to crowd the table and its inline filters. Older provider observations can also lack an airline name.

## Decision

Use a modal filter drawer with an Apply action and removable summaries above the table. Apply an inclusive date range to the first outbound departure in the origin airport’s time zone. Filter and sort the existing aggregated results before showing ten itineraries per page. Applying or removing filters and changing sort order starts at the first page.

Prefer the airline name supplied by the provider. Resolve legacy carrier codes against the bundled Wikidata airline designator directory from aviation-names 1.1.19. Keep the existing airline logos and show a code badge when an image is unavailable. [Wikidata airline designators](https://www.wikidata.org/wiki/Property:P229) · [Wikidata licensing](https://www.wikidata.org/wiki/Wikidata:Licensing)

## Rationale

A date filter based on the local departure day matches the date displayed in the table. The watch endpoint already supplies the complete set of current matching itineraries, so local filtering and paging avoid extra requests. The bundled directory supplies names for many older records without a provider refresh or network lookup.

## Consequences

The watch endpoint and database schema support the interaction as they are. Pagination limits rendered rows. The browser still receives all current matching itineraries for the watch. Provider names take precedence over the directory snapshot, and an unresolved airline is shown by its code.
