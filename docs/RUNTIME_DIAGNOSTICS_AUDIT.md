# Runtime, tracing and visual-feedback audit — 2026-12-06

This audit follows the existing visualization/report integration audit. It fixes
reproducible gaps without receiver access, capture mutation or historical report
regeneration.

| Finding | Implemented change |
| --- | --- |
| API failures lack consistent correlation | X-Trace-ID on handled responses, frontend error IDs and recent execution trace |
| HTTP requests cannot be associated with queued work | Operation and returned job/maintenance IDs retained in sanitized events |
| Unexpected handler exception closes connection silently | Correlated 500 response, stack logging and continued service availability |
| Capacity rejection cannot be correlated | Generated trace ID and explicit server-capacity event |
| Empty overload response appears as malformed JSON | Actionable busy/unavailable message with trace ID |
| Diagnostics lose the context users are inspecting | Live refresh toggle, manual snapshot refresh and summary copy |
| Catalog enumerates an unbounded directory before applying visit budget | Enumeration bounded before sorting; explicit visit/depth truncation |
| Catalog stops without reporting incompleteness | Truncation flag and visible reason, independent of file count |
| Preview can remain indefinitely busy | 45-second deadline, settled busy state and retry action |
| Loading feedback is absent | Accessible busy state, subtle progress line and reduced-motion styling |
| Next PDF page retains the previous vertical offset | New page starts at top while preserving zoom |
| Report publication has no build trace | Generation ID, start/completion UTC, duration and output count/bytes |
| Report manifest counts cannot be verified | Optional count validation with legacy manifest compatibility |

Trace retention is 256 events; successful health/diagnostic reads are excluded.
Queries, bodies, tokens, positions, agents and full file paths are not retained.
Counters are local to the web-service lifetime, not a durable complete audit log.
Error/slow/POST events also use the existing bounded rotating service log.
Report size is the logical hashed-file inventory, not allocated disk usage; timing
excludes lock waiting and final fsync/publication. Existing report metadata is
shown as recorded and is not implicitly asserted to have just been hash-verified.

Validation covers correlation across idempotent requests, bounded/filtered traces,
injected unexpected exceptions, visit/depth limits, preview deadlines and retries,
manifest statistics and legacy verification. Browser checks use saved scans to
inspect the dialog, filtering, report metadata and PDF loading/settled states.
The associated validation log records final counts and deployment evidence.

These checks do not prove every possible hardware, timing or failure condition.
PSD-only recordings still cannot recover complex IQ phase or establish absolute
RF calibration. No transmit or RF control action is part of this audit.
