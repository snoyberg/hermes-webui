# Topics in one conversation

The optional Topics view reads a private snapshot alongside Workbench. Chat
remains one conversation: filtering is a reading aid, not a change to model
context, composer, send destination or notification policy. Choose Topics to
browse Active items, change state or group by project. Each path to a shared
topic opens the same brief. Show messages and message labels open a plain-text
history filter. All messages returns to native chat. No automatic classification
or in-browser editing is performed.

## Activation and refresh

Use authenticated WebUI over HTTPS or localhost (Web Crypto is required for
message labels). Set `HERMES_WEBUI_STATE_DIR`, `HERMES_WORKBENCH_SESSION`
(the exact 12 lowercase hex session ID), and `HERMES_WORKBENCH_PROFILE`
for both the WebUI process and the publisher. Restart WebUI after changing
its environment and reload the browser. The existing Workbench private
path checks apply; use an owner-only state directory with safe ancestors.
A status snapshot is not required. The authenticated Workbench poll reads
`topics.json` every few seconds, only for the bound session/profile. Missing,
invalid or wrong-owner data removes the view. Remove the file to disable it.

Group by Project exposes a separate Project brief for each published path.
A brief lists subprojects and matching topics (including descendants, once
per topic, across all states). Topic briefs remain available without project
records. The top-level `projects` array is optional (up to 200 records);
use stable unique IDs and unique paths. Match paths exactly, separating
levels with ` / `. A topic can belong to multiple paths.

Prepare a private JSON input with the following shape (synthetic values):

```json
{
  "session_id": "abcdef123456", "profile": "example", "created_at": 1700000000,
  "updated_at": 1700000300,
  "projects": [{
    "id": "events", "path": "Events", "summary": "Public meetings",
    "request": "Plan events", "approved": "Budget", "proposed": "Calendar",
    "work": ["Schedule"], "evidence": ["Minutes"]
  }],
  "topics": [{
    "id": "library", "title": "Reading group", "state": "Active",
    "summary": "Room available", "projects": ["Events / Library", "Books"],
    "request": "Find a room", "approved": "Ask about availability",
    "proposed": "Reserve the room", "work": ["Choose a time"],
    "evidence": ["Room is free"], "links": ["https://example.org/"], "messages": [0]
  }]
}
```

Use the exact saved session creation timestamp, Unix seconds for `updated_at`,
unique string IDs, and Active, Deferred, Monitoring, Exploring or Completed.
Use empty strings or arrays for absent details. Reference only reviewed,
nonempty user/assistant string messages by zero-based index in the raw session
messages array, counting tools and hidden entries. Do not use visible row
numbers. From the WebUI checkout, with the same UID and environment:

```sh
set -eu
umask 077
tmp=$(mktemp "$HERMES_WEBUI_STATE_DIR/.topics.XXXXXXXX")
trap 'rm -f -- "$tmp"' EXIT
python -m api.topics < "$PRIVATE_INPUT" > "$tmp"
mv -T -- "$tmp" "$HERMES_WEBUI_STATE_DIR/topics.json"
```

The stamp step adds required `message_hashes` keyed by decimal index, each
lowercase SHA-256 of UTF-8 role, a zero byte, and exact UTF-8 content. No
message bodies are copied. The final file must be a private regular file
(mode 0600, one link, at most 512 KiB). Keep snapshot and hashes private.
The browser skips unverified, changed or shifted references rather than
searching for a similar message. Identical role/content at the same index is
indistinguishable. Stamp against the reviewed session version, not unattended
against possibly stale indices. Recheck mappings after edits or compression;
when only updating brief text, preserve the existing hashes. A new session ID
requires explicit rebinding. No writer service is installed.

## Local verification

Run `./scripts/test.sh -q tests/test_topics.py tests/test_workbench.py`.
With Python Playwright and Chromium available, run
`python -m scripts.preview_workbench PRIVATE_OUTPUT_DIR [CHROMIUM_EXECUTABLE]`
for an authenticated disposable loopback fixture and screenshots. Append
`--history` to exercise a paged transcript. Loading older filtered messages
reads full history on demand without replacing the native chat window or
advancing its paging cursor.
