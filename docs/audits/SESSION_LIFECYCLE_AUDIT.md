# Console and session lifecycle audit — 2026-12-02

## Resolved findings

- Integrated the GUI atlas branch with the main console, session selection and
  legacy reports. Reversed time intervals are rejected; malformed summary maps
  cannot cause HTTP 500. Atlas and summary paths stay inside the session, atlas
  payloads have a 64 MiB limit and optional data collections must contain objects.
- Queue admission no longer overlooks requests beyond the first 200 alphabetical
  filenames. Pending requests and status entries reject filesystem symlinks.
- Added durable session metadata, archive/unarchive, reversible trash/restore,
  explicit confirmed Empty trash, asynchronous ZIP packaging and checked imports
  with explicit collision errors. Empty trash validates entries and rejects links
  before deleting, under the same admission, guard and lease checks.
- Session maintenance uses admission, storage, runner and receiver leases; it
  refuses active captures, active workbench jobs and held report-publication locks.
- Added current/archive/search controls, metadata and delete dialogs, progress,
  package downloads, upload progress and restore controls. Removed-session
  selections are reconciled on the next snapshot.
- Blocked root session aliases and external saved-preview links. Package/import
  jobs can be cancelled before publication; source and directory changes during
  packing prevent publication. Native runner leases are tested as well as injected
  test executors.
- Added saved setup/load controls with scheduling fields removed, so a saved
  configuration cannot accidentally replay a stale schedule.
- Added published visualization discovery across all scan-mode directories with
  bounded cached results. Saved-frame discovery supports legacy file names;
  previews apply both masked and estimated bins.

## Validation scope

Tests use simulated receivers and temporary sessions, not production captures.
Coverage includes byte-preserving trash/restore, archive flags, metadata Unicode,
ZIP round trips, checksum failures, external links, unsafe paths, duplicate IDs,
source-name collisions, incomplete uploads, leases, simultaneous operations,
cooperative cancellation, authenticated HTTP uploads/downloads, queue ordering beyond 200 entries, saved
previews across acquisition modes, atlas schema damage and browser setup/filter
logic. Existing GUI, runner, workbench, scientific and report suites are also run.

## Explicit bounds

This adds no automatic trash purge; permanent deletion happens only through the
explicit confirmed Empty trash action. Import supports this
application's versioned ZIP format; it does not guess how to execute arbitrary
foreign archives. External session links must be made self-contained before
packing. The library snapshot indexes 1,000 recent sessions, the visual gallery
shows up to 200 published assets and operation history shows 30 recent jobs.
Full dataset files remain in the session and are included in packages. A process
restart interrupts a background maintenance task; it is reported, never falsely
marked completed or silently resumed. Disk-space checks are a preflight estimate;
write failures preserve the source session and do not publish partial imports.

## CI follow-up: maintenance completion races (2026-12-19)

The v1.15.0 Ubuntu/Python 3.9 SciPy run exposed two scheduling races in session
maintenance. A snapshot could read a running state and then see ownership already
released, falsely labeling the operation interrupted. Conversely, the worker
could publish completion before cleanup and ownership release, so the next
request still received HTTP 409.

Snapshots, progress publication and terminal ownership transitions now share the
store lock. Cleanup finishes before terminal publication; publishing the final
state and clearing the reservation form one transition. Cleanup errors produce a
failed operation and still release ownership. Deterministic event-gated tests
reproduce premature completion and terminal publication, and verify cleanup-error
recovery. The existing trash-lease and HTTP package roundtrip regressions remain
enabled; no timing allowances or test coverage were removed.
