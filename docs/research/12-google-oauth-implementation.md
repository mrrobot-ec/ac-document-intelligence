# Google OAuth in Next.js — Implementation Layer (June 2026)

> **Why this matters (Option A, M2):** the policy layer (scopes, 7-day testing tokens) is in doc 03; this is the wiring. Verdict up front: **hand-roll the flow with `google-auth-library` — do not pull in Auth.js.**

## Key Takeaways

- **Hand-rolled beats Auth.js for this app.** Auth.js solves multi-user session management; we need one consent click → one refresh token → one Postgres row. Two route handlers + a token row is *less* code than provider config + callbacks + rotation logic. Bonus argument for the README: Auth.js v5 is **still beta in 2026 and moved to maintenance mode under the Better Auth team (Sept 2025)** — "deliberately hand-rolled rather than adopt a beta framework I don't need" reads senior.
- **The #1 footgun: refresh-token capture.** Google returns `refresh_token` **only on first authorization**. Always send `access_type: 'offline'` AND `prompt: 'consent'`. If it's ever missing, the user must revoke at myaccount.google.com/permissions.
- **The flow** (all names verified against Google's web-server OAuth doc):
  1. `/api/google/connect`: `oauth2Client.generateAuthUrl({ access_type:'offline', prompt:'consent', include_granted_scopes:true, scope:['https://www.googleapis.com/auth/drive.readonly'], state })` — `state` = `crypto.randomBytes(32).toString('hex')` stored in a signed httpOnly cookie, compared on callback (CSRF).
  2. `/api/google/callback`: verify state → `const { tokens } = await oauth2Client.getToken(code)` → **check `tokens.scope` includes drive.readonly** (see granular consent below) → encrypt & store.
  3. Per request: fresh `OAuth2Client`, `setCredentials({ refresh_token, expiry_date: <past> })`, listen to `'tokens'` event to persist rotations.
- **Granular permissions now bite (web apps since Jan 7, 2026):** users can **uncheck individual scopes** at consent. Never assume requested == granted — check `tokens.scope` after exchange; if Drive wasn't granted, show "reconnect with Drive access" instead of failing downstream. (Official guidance: "always check which scopes were granted... disable relevant features.")
- **Auto-refresh gotcha:** google-auth-library refreshes the access token **only if `expiry_date` is set** on credentials (issues #261/#2350). Storing only the refresh token? Set a past `expiry_date` to force refresh on first use.
- **`invalid_grant` = the 7-day testing-mode expiry (or revocation).** Catch it on any Drive call → mark connection `stale` → render the prominent "Reconnect Google Drive" CTA. This is a *designed-for* state, not an error page.
- **Redirect URIs:** `http://localhost:3000/...` is explicitly allowed (localhost exempt from HTTPS rule); register localhost + the production Vercel URL in the same OAuth client (multiple URIs supported). Vercel *preview* URLs rotate and can't be registered — demo on localhost + one prod URL.
- **Token storage:** AES-256-GCM via Node's built-in `crypto` (key in env, store ciphertext+IV+authTag); token never serialized to the client. One sentence in the README: "prod would use KMS; demo uses env-keyed AES-GCM."

## Sources

- [Google — OAuth 2.0 for Web Server Applications](https://developers.google.com/identity/protocols/oauth2/web-server) — generateAuthUrl params, state/CSRF, getToken, 'tokens' event, localhost exemption, invalid_grant.
- [Google — Handle granular permissions](https://developers.google.com/identity/protocols/oauth2/resources/granular-permissions) (updated 2026-05) — `tokens.scope` checking, disable-on-denial guidance.
- [Workspace Updates — granular OAuth consent in web apps](https://workspaceupdates.googleblog.com/2025/11/granular-oauth-consent-in-webapps.html) — Jan 7 2026 web-app rollout.
- [Auth.js → Better Auth announcement (discussion #13252)](https://github.com/nextauthjs/next-auth/discussions/13252) — maintenance mode Sept 2025; Better Auth recommended for new projects. Corroborated by [#13382](https://github.com/nextauthjs/next-auth/discussions/13382) and [LogRocket 2026 auth-library review](https://blog.logrocket.com/best-auth-library-nextjs-2026/).
- [Auth.js refresh-token rotation guide](https://authjs.dev/guides/refresh-token-rotation) / [Google provider](https://authjs.dev/getting-started/providers/google?framework=next-js) — for comparison: the config keys (`authorization.params`), `account.refresh_token`, one-time-use + race-condition warnings.
- [google-api-nodejs-client #261](https://github.com/googleapis/google-api-nodejs-client/issues/261) / [#2350](https://github.com/googleapis/google-api-nodejs-client/issues/2350) — expiry_date-required auto-refresh gotcha.
- [Nango — invalid_grant guide](https://nango.dev/blog/google-oauth-invalid-grant-token-has-been-expired-or-revoked) / [Unified.to — missing refresh token](https://unified.to/blog/why_google_oauth_returns) — 7-day testing expiry, recovery.
- [Vercel community — preview URLs vs Google OAuth](https://community.vercel.com/t/google-oauth-redirect-url-with-vercel-preview-urls-supabase/6345) — preview-URL caveat.
- AES-GCM patterns: [Node crypto guide](https://medium.com/@tony.infisical/guide-to-nodes-crypto-module-for-encryption-decryption-65c077176980), [keyring-node](https://github.com/fnando/keyring-node), [OWASP Node crypto](https://www.nodejs-security.com/blog/owasp-nodejs-authentication-authorization-cryptography-practices).
