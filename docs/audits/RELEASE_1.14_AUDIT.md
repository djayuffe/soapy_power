# Release audit — 1.14.0, 2026-12-14

Whole-repository audit before the first tagged release of this fork: CI state, static analysis, portability,
the previous audits, documentation and packaging. It started from `master` at `f6b0417` plus the uncommitted
map-context work on the runner host. No receiver was opened; no historical capture or session report was modified.

## Findings and fixes

| Finding | Change |
| --- | --- |
| CI had been red on `master` since 2026-12-02 (`e34c424` Windows, `5b066dc` static, `7ab01ad` Python 3.9). A configured matrix is not evidence; these commits were never validated on those platforms. | Every job fixed below; the release merges only on a green run. |
| Static job: 26 `ruff check --select E9,F` errors (unused variables and imports, fixtures imported across test modules) and 12 listed modules out of `ruff format`. | Removed the dead assignments and imports; shared fixtures (`server`, `archive`) moved to `tests/conftest.py`; listed modules reformatted. |
| 675 text reads and writes relied on the platform default encoding. On Windows (cp1252) reports, templates and manifests failed to decode or encode `·`, `→` and other UTF-8 text. | Every text-mode `open`, `read_text` and `write_text` in `soapypower/`, `tools/`, `tests/` and `examples/` names `encoding='utf-8'`. |
| Report bundles recorded inputs with `os.path.relpath`, which raises when the repository and the report are on different Windows drives; manifest keys used `\` there. | `portable()` writes `/`-separated paths; an input on another volume is named `repo/…` or `external/<name>`, never by an absolute path. `verify()` accepts older `\` manifests. |
| The Visuals catalog named files with OS separators, so the 3D observatory was not ranked first on Windows. | Catalog names are `/`-separated. |
| Vendored browser assets are pinned by SHA-256, but Windows checkouts converted their line endings and broke the hash (Natural Earth coast asset). | `.gitattributes` marks `soapypower/web/*/vendor/**` as `-text`. |
| On Python 3.9 reportlab refuses to import; the PDF navigation fallback copied its multi-line instructions into the report status, and the summary lost the page count. | The fallback reason is the first line of the import error; the page count is reported with or without navigation. |
| With pypdf 6.17 and earlier, PDF contents and footer links stored a bare page number, which viewers treat as a remote destination. | Numeric destinations are resolved to the page objects before writing. Tested with pypdf 6.17 and 7.4. |
| Two tests rely on POSIX tools: the native runner lease (flock) and Poppler `-bbox` output. | Skipped on Windows with the reason stated, like the other runner tests. |
| Map context work on the runner host (uncommitted): provider refusals, persisted job state, gateway retry, sea-view camera aids, DTM ocean refinement. | Reviewed, tested and included. Ocean refinement now follows the sea-level scenario instead of datum zero; documented. |
| `docs/SPURS.md` carried an assistant tooling note (`edit_version`, `shared_live`) and told readers to copy session results into `docs/results/`. | Tooling note removed; the pitfall now says not to commit session reports, because they can locate the observer. |
| 14 audit documents and 17 guides were spread over the repository root and `docs/`; `README.rst` duplicated the README and held the only CLI reference. | Guides in `docs/`, audits in `docs/audits/` with an [index](README.md), the CLI reference in [`docs/CLI_REFERENCE.md`](../CLI_REFERENCE.md) (its usage block matches `soapy_power --help` line for line), every relative link rewritten and checked. |
| `MANIFEST.in` listed each root document by name. | Includes `docs/**/*.md` and prunes `docs/results/`. |

## Previous audits

Each audit's findings are marked fixed in its own record. The [audit index](README.md) maps every audit to the
regression modules that cover it. All of those pass on the release commit. Numeric bounds stated in the newer
audits were checked against the code:

- request trace IDs;
- the PDF preview cache (32 MiB, six pages, 32 metadata entries);
- the launch-agent backstop (`RunAtLoad`, 15 s `StartInterval`);
- the stable SNR conversion.

No stale code references were found in the audits. The open items are listed in the
[index](README.md#open-items).

## Verification

- `ruff check --select E9,F soapypower tools tests`, `ruff format --check` on the listed modules,
  `shellcheck -S warning`, and `node --check` on every console script.
- The full suite runs on Ubuntu 24.04 and Windows with Python 3.9 and 3.12, and on macOS Intel with Python 3.12.
  macOS arm64 is the real runner host.
- `python -m build` and `twine check` produce the sdist and wheel. The wheel carries the console assets,
  including `atlas.js` and the vendored GeoQFH assets.
- Markdown links were checked across the repository.
