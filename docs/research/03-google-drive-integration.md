# Google Drive Integration — OAuth, Folder Sync, Downloads (June 2026)

> **Why this matters:** Option A requires "connect Google Drive via OAuth, point at a folder, new files get picked up automatically." This research settles scope choice, change detection strategy, and the gotchas that would otherwise burn a day (the `drive.file`+Picker trap, 7-day token expiry in Testing mode, quota-unit model). Researched June 2026 against official Google docs.

## Key Takeaways

- **Use `drive.readonly` and keep the OAuth project in Testing mode.** `drive.file` + Google Picker does *not* work for "watch a folder": selecting a folder grants access only to the folder resource itself, not to existing files inside it and not to files added later. `drive.readonly` is a **restricted** scope, but restricted scopes are fine unverified while in Testing mode — exactly this scenario.
- **Testing-mode costs:** max 100 test users, an "unverified app" interstitial at consent, and **all grants (including refresh tokens) expire 7 days after consent** for apps requesting sensitive/restricted scopes. Document the weekly re-auth in the README; it's the accepted tradeoff vs. a CASA security assessment for restricted-scope verification.
- **For change detection in a demo, poll `files.list` with a `q` filter on the folder** (every 30–60s via cron or a "Sync now" button). The Changes API (`changes.getStartPageToken` → `changes.list`) is the robust production pattern but is account-wide — it cannot filter by folder server-side. Push notifications (`changes.watch`) require a public HTTPS webhook, channels expire (max 1 week for `changes`, **1 day** for `files`) with **no automatic renewal** — overkill for a demo.
- **Download blobs (PDF/CSV/HTML) with `files.get` + `alt=media`;** `files.export` is only for Google-native Docs/Sheets/Slides and caps exports at 10 MB. Use `md5Checksum` (and `sha256Checksum`) for dedup — absent for Docs-editor files and shortcuts.
- **Node client:** `googleapis` (v173.x, Node ≥18) is the kitchen-sink package; the standalone **`@googleapis/drive`** (v20.2.0) is the lighter, officially recommended alternative for faster cold starts (relevant on Vercel). Auth via `google-auth-library`'s `OAuth2Client`; capture the refresh token from the `'tokens'` event and store server-side.
- **Quota model:** the official limits page now uses *quota units* — 1,000,000 units/min per project, 325,000 units/min per user (`files.list` = 100 units, `files.get` = 5, download = 200). Older articles still cite "12,000 queries/min." Batch requests do **not** save quota (n batched calls count as n). A 30-second poll is orders of magnitude under quota.
- Request `access_type: 'offline'` in `generateAuthUrl` to get a refresh token; Google only returns the refresh token on **first** authorization (add `prompt: 'consent'` to force re-issuance — that flag specifically is unverified).

## Findings

### 1. OAuth 2.0 setup and scope choice

Scope classification (official Drive scopes doc): `drive.file` is **non-sensitive/recommended** ("Create new Drive files, or modify existing files, that you open with an app") and needs only basic verification. `drive.readonly` ("View and download all your Drive files") and full `drive` are **restricted** — they require restricted-scope OAuth verification, and apps that store/transmit restricted-scope data on servers "must go through a security assessment" (CASA). Google actively pushes migration to `drive.file` + Picker.

**The catch for this app:** with `drive.file`, per-file access is granted when a user picks a file via the Picker, when the app creates a file, or via "Open with." Picking a *folder* (Picker `setSelectFolderEnabled`) grants access to the folder item only — community threads confirm "drive.file doesn't give you access to files within a folder that was picked," and nothing grants access to *future* files dropped into that folder. So an auto-ingest folder watcher needs `drive.readonly` (full `drive` adds write access you don't need).

Audience rules (Google Cloud support doc, current): Testing mode allows up to **100 test users**; "authorizations by a test user will expire seven days from the time of consent," including refresh tokens issued with offline access — exception only for apps requesting just name/email/profile. An app pushed to "In Production" but unverified gets a cap of 100 new users total plus the unverified-app warning for sensitive/restricted scopes.

Refresh-token handling: web server flow — `generateAuthUrl({access_type:'offline', scope:[...]})`, exchange the code via `getToken(code)`, persist tokens from the `'tokens'` event ("this tokens event only occurs in the first authorization"), `setCredentials()` on later requests; the client auto-refreshes access tokens. Refresh tokens also die after ~6 months of non-use or password change (googleapis README).

### 2. Detecting new/changed files in a folder

Three options, verified against official docs:

**Changes API (production-grade):** call `changes.getStartPageToken` once, store it; poll `changes.list(pageToken)`; page via `nextPageToken`; when exhausted, persist `newStartPageToken` for the next poll. Tokens are opaque; parameters include `includeRemoved`, `restrictToMyDrive`, `spaces`. Crucially, changes are tracked **account-wide** — there is no server-side folder filter, so you must inspect each change's file metadata (`file.parents`) client-side to keep only your watched folder (also confirmed by Emptor's write-up). Efficient (no missed events, handles renames/deletes) but more bookkeeping.

**`files.list` polling (demo-grade, recommended here):** query with `q` like `'FOLDER_ID' in parents and trashed = false`, optionally `modifiedTime > '...'`, requesting `fields` such as `files(id,name,mimeType,md5Checksum,modifiedTime,size)` (exact `q` syntax unverified — see the Drive "search files" guide). Folder-scoped, stateless apart from a last-sync timestamp, trivially testable. Combine a 30–60s poll (or Vercel Cron + a manual "Sync now" button) with checksum/fileId dedup in your DB.

**Push notifications:** `files.watch`/`changes.watch` create a channel with `id` (≤64 chars), `type: "web_hook"`, `address` (HTTPS, valid non-self-signed cert). Expiration: default 3600s; max **86,400s (1 day)** for `files`, **604,800s (1 week)** for `changes`. "Currently, there's no automatic way to renew a notification channel" — you re-`watch` before expiry. Notifications are thin (headers like `X-Goog-Resource-State`, `X-Goog-Changed`; initial `sync` message); for `changes` you still call `changes.list` to learn what changed. Not worth it at this scale, and awkward in local dev.

### 3. Downloading content

From the official downloads guide: for blob files (PDFs, HTML, CSVs) use `files.get` with `alt=media`. It only works for content actually stored in Drive; Google-native files (MIME types `application/vnd.google-apps.*`) must go through `files.export` with a target `mimeType` (e.g., Sheet → `text/csv`, Doc → `application/pdf`), and "exported content is limited to 10 MB." Partial downloads via `Range` headers are supported for blobs but not for exports. A metadata-only scope cannot download content.

Detect type from the `mimeType` field; branch: native Google type → export, otherwise → `alt=media`. For dedup, `md5Checksum` and `sha256Checksum` are output-only metadata fields, "only populated for files with content stored in Google Drive; not populated for Docs Editors or shortcut files" — fall back to `modifiedTime` + `size` for exported docs. Shortcuts have MIME type `application/vnd.google-apps.shortcut`; resolve the real file via `shortcutDetails.targetId`/`targetMimeType` before downloading (field names unverified). Shared drives: pass `supportsAllDrives=true` on file calls and `includeItemsFromAllDrives` on lists (unverified). In Node: `drive.files.get({fileId, alt:'media'}, {responseType:'stream'})` streams the body (pattern unverified).

### 4. Node.js client

Current state (verified via npm registry, June 2026): `googleapis` is at **173.0.0**, requires Node ≥18; it bundles every Google API and is large. The README's official guidance: "If you need to reduce startup times, you can alternatively install a submodule as its own dependency" — for Drive that's **`@googleapis/drive`**, currently **20.2.0**, same codebase/types, much smaller install. On Vercel serverless functions the standalone package is the better default (cold-start/bundle size).

Auth: `google-auth-library` (v10.x) provides `OAuth2Client(clientId, clientSecret, redirectUri)`. Flow for a Next.js app:
1. Route A redirects to `oauth2Client.generateAuthUrl({access_type:'offline', scope:['https://www.googleapis.com/auth/drive.readonly']})`
2. Callback route exchanges `getToken(code)`
3. Persist `tokens.refresh_token` server-side (DB row keyed to your session/user — never in client storage)
4. On each API call, `setCredentials({refresh_token})` and let the client mint access tokens automatically
5. Listen to the `'tokens'` event to persist rotated/new tokens

Pass the authed client as `google.drive({version:'v3', auth: oauth2Client})` or `drive({version:'v3', auth})` from the standalone package. NextAuth/Auth.js can also handle the Google OAuth dance and surface the refresh token (unverified).

### 5. Rate limits and quotas

The official limits page expresses Drive quotas in **quota units** — flag this as a recent change; most third-party articles still cite "12,000 queries per 60s per project / 2,400 per user." Current numbers: **1,000,000 quota units/min per project**, **325,000 quota units/min per user per project**, free up to 400,000,000 units per 24h. Per-method costs: read (`files.get`) = 5 units, list (`files.list`) = 100, download = 200, edit = 50. There's also a 1 TB/day egress threshold and a 750 GB/day upload limit. Practical translation: a 30-second `files.list` poll (~2,880 list calls/day ≈ 288k units) plus downloads is multiple orders of magnitude under quota — rate limits are a non-issue for a single-user demo.

On exceeding limits you get `403: User rate limit exceeded` or `429: Rate limit exceeded`; the prescribed handling is truncated exponential backoff: `min((2^n) + random_ms, maximum_backoff)` with max backoff typically 32–64s. Batch requests: up to 100 calls per HTTP request, but each inner call still counts individually toward quota — batching saves HTTP round-trips only.

## Sources

- [Choose Google Drive API scopes](https://developers.google.com/workspace/drive/api/guides/api-specific-auth) — official scope classifications, verification/security-assessment requirements.
- [Manage App Audience (OAuth publishing status)](https://support.google.com/cloud/answer/15549945) — 100-test-user limit, 7-day consent/refresh-token expiry in Testing, unverified-production caps.
- [Retrieve changes (Changes API guide)](https://developers.google.com/workspace/drive/api/guides/manage-changes) — getStartPageToken/changes.list/newStartPageToken flow; no folder-level filtering.
- [Notifications for resource changes (push guide)](https://developers.google.com/workspace/drive/api/guides/push) — HTTPS/cert requirements, channel expiry (1-day files / 1-week changes), no auto-renewal.
- [Download and export files](https://developers.google.com/workspace/drive/api/guides/manage-downloads) — alt=media, files.export 10 MB limit, Range, webContentLink/exportLinks.
- [Usage limits](https://developers.google.com/workspace/drive/api/guides/limits) — current quota-unit model, per-method costs, 403/429 + exponential backoff.
- [Google Picker overview](https://developers.google.com/workspace/drive/picker/guides/overview) — Picker+drive.file pairing.
- [googleapis/google-api-nodejs-client (GitHub README)](https://github.com/googleapis/google-api-nodejs-client) — submodule-package recommendation, OAuth2Client flow, 'tokens' event.
- npm registry — `googleapis@173.0.0` (Node ≥18), `@googleapis/drive@20.2.0` (queried June 2026).
- [drive.file scope folder limitation (Apps Script community)](https://groups.google.com/g/google-apps-script-community/c/_W-NKbttfbo) and [google-cloud-dev thread](https://groups.google.com/g/google-cloud-dev/c/1CBdRc8oW-w) — drive.file does not grant access to files inside a picked folder.
- [Demystifying the Google Drive Changes API — Emptor](https://www.emptor.io/blog/demystifying-the-google-drive-changes-api) — changes.list can't filter by folder; client-side filtering required.
- [Method: changes.list](https://developers.google.com/workspace/drive/api/reference/rest/v3/changes/list) / [Method: files.get](https://developers.google.com/workspace/drive/api/reference/rest/v3/files/get) — REST references.
- [Improve performance (batch requests)](https://developers.google.com/workspace/drive/api/guides/performance) — ~100 calls per batch; each counts toward quota.
- [Google OAuth 100 User Limit — Unipile (2026)](https://www.unipile.com/google-oauth-100-user-limit/) — third-party confirmation of testing-cap behavior.
- [Uppy issue #4793](https://github.com/transloadit/uppy/issues/4793) — ecosystem migration away from restricted scopes under Google policy pressure.
