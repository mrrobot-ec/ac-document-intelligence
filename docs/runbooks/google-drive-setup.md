# Runbook — Google Drive Connection Setup (one-time, ~10 minutes)

What you need: a Google account. No billing, no Google verification review — the app runs in **Testing** mode on purpose.

## A. Google Cloud Console (one-time)

1. Go to [console.cloud.google.com](https://console.cloud.google.com) → project dropdown → **New Project** → name `ac-docintel` → Create (select it).
2. **APIs & Services → Library** → search **"Google Drive API"** → Enable.
3. **APIs & Services → OAuth consent screen** (now under "Google Auth Platform"):
   - User type: **External** → Create.
   - App name `DocIntel`, your email as support + developer contact → Save.
   - **Audience / Publishing status: keep "Testing"** — this is what lets us use the restricted `drive.readonly` scope without Google's verification/CASA audit.
   - **Test users → Add users**: add the Google account whose Drive holds the documents (your own gmail). Max 100.
   - Scopes screen: you can add `https://www.googleapis.com/auth/drive.readonly` here, but it's optional — the app requests it at runtime either way.
4. **APIs & Services → Credentials → Create credentials → OAuth client ID**:
   - Application type: **Web application**, name `docintel-local`.
   - **Authorized redirect URIs** — add BOTH now (multiple URIs per client are fine):
     - `http://localhost:8000/api/google/callback` (FastAPI dev — http://localhost is explicitly allowed)
     - your deployed URL later, e.g. `https://docintel.yourserver.com/api/google/callback`
   - Create → copy **Client ID** and **Client Secret**.
5. Put them in `.env`: `GOOGLE_CLIENT_ID=...`, `GOOGLE_CLIENT_SECRET=...`, `GOOGLE_REDIRECT_URI=http://localhost:8000/api/google/callback`.

## B. Drive side

6. In Google Drive, create the watched folder (e.g. `Fund Documents`), and drag in the generated corpus (`sample-data/generated/pdfs/` contents — unzip `generated-docs.zip` first; optionally the `extras/` too).

## C. In the app (every connect)

7. Click **Connect Google Drive** → Google shows the consent screen with an "unverified app / Testing" interstitial (expected — click Continue) → **make sure the Drive checkbox is ticked** (granular consent lets users uncheck it; the app verifies `tokens.scope` and will tell you if you missed it).
8. Pick the watched folder in the folder picker → done. The 15s poller takes it from here; "Sync now" forces an immediate pass.

## D. Things that will happen and are normal

- **Refresh tokens expire after 7 days in Testing mode.** The app detects `invalid_grant`, marks the connection stale, and shows a **Reconnect** button — click it weekly. (Production path: restricted-scope verification + CASA assessment; documented, not needed for the demo.)
- The consent screen warns "Google hasn't verified this app" — expected in Testing.
- If you ever need a fresh refresh token manually: revoke the app at [myaccount.google.com/permissions](https://myaccount.google.com/permissions) and reconnect (the app always sends `prompt=consent`, so usually unnecessary).
- Quota is a non-issue: the 15s poll consumes ~0.2% of the per-user Drive API budget.

## E. For the deployed demo (optional)

Add the server's HTTPS callback URL to the same OAuth client (step 4), set the env vars on the server, and add any additional Google account to **Test users** if it should connect its own Drive (or just demo with your account).
