# Items in a bound conversation

Items is an optional, read-only explorer alongside Chat and Topics. Open Items,
choose a top-level Item, then use Child Items or the breadcrumb path to move
between levels. The current Brief appears first; expand Revision history and
Evidence for previous versions, sources, actors, dates, and associated Items.
Refresh rereads the tree and the current Item so that CLI corrections are
visible. Returning to Chat keeps the existing transcript and composer mounted.
Items does not affect the send destination or model context.

## Synthetic preview configuration

Use an authenticated WebUI and a disposable synthetic store created by the
Rocky Items CLI. Set these variables on the WebUI process, then restart it:

| Variable | Value |
| --- | --- |
| `HERMES_WORKBENCH_SESSION` | Exact saved session ID (12 lowercase hex characters) |
| `HERMES_WORKBENCH_PROFILE` | Exact profile owning that session |
| `HERMES_ITEMS_BINARY` | Absolute path to the trusted Rocky executable |
| `HERMES_ITEMS_STORE` | Absolute path to the existing private synthetic Items store |

Existing Workbench state-directory and session binding checks apply; neither a
Workbench status file nor a Topics snapshot is required. Only the bound
conversation in the active profile offers Items. Remove either Items setting and
restart to disable it. The WebUI does not initialize the store. Keep the binary
and store under operator control; the prototype is not for production or real data.

The authenticated `GET /api/workbench/items?session_id=…` reads the tree. With
an additional positive decimal `item_id` it inspects that Item. Both responses
are non-cacheable. Operation names and filesystem paths are not request
parameters. Rust owns SQLite; WebUI calls the CLI without a shell, with a
five-second deadline, and reports failures simply as Items unavailable.

## Verification

Run `./scripts/test.sh -q tests/test_items_explorer.py tests/test_topics.py tests/test_workbench.py`.
With existing Python Playwright and Chromium, run
`python -m scripts.preview_workbench PRIVATE_OUTPUT_DIR [CHROMIUM_EXECUTABLE] --items ABSOLUTE_ROCKY_BINARY`
for a disposable authenticated loopback fixture. The script creates its own
synthetic store and removes it at exit; it does not use a configured store.
