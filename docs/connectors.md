# Zoom, Google Meet and HubSpot

Both connectors bring meetings in without uploads. Set them up on the **Settings** page.

> **Not yet tested against live Zoom or Google.** Both are built from the vendors' API
> documentation and tested against recorded-shape fixtures. Please report what breaks.

## Zoom

Zoom posts a webhook when a cloud recording is ready. ReplayCue checks its signature, then the
worker downloads the meeting's **transcript** if Zoom made one (it names each speaker), otherwise
the **audio** (M4A, else MP4), and analyzes it.

Needs: a Zoom plan with cloud recording. For the transcript, turn on *Audio transcript* in Zoom's
cloud recording settings.

1. In the [Zoom App Marketplace](https://marketplace.zoom.us/), create a **General app** (or a
   *Webhook only* app) for your account.
2. Under **Features → Access**, copy the **Secret Token**. In ReplayCue, an administrator pastes it
   into Settings → Zoom → Secret Token.
3. Under **Event subscriptions**, add one subscription with the **endpoint URL** shown in Settings,
   and pick **one** of these events:
   - *All Recordings have completed* (`recording.completed`): fires as soon as the recording is
     ready. Uses the transcript if it's already there, otherwise the audio.
   - *Recording transcript files have completed* (`recording.transcript_completed`): waits for
     Zoom's transcript. Speaker names are better; it arrives later.

   Subscribing to both imports each meeting twice.
4. Zoom validates the URL when you save; ReplayCue answers that check automatically.

ReplayCue downloads with the short-lived `download_token` Zoom puts in the event (valid 24 hours),
so no Zoom API credentials are stored. If a call fails with "HTTP 401" or "HTTP 403", the event
arrived without a usable token: check the app's recording scopes and that recordings aren't
restricted to signed-in viewers.

The Imports page separates accepted calls from connector deliveries rejected before a call was
created. Rejected deliveries are recorded only after signature verification, and only the source,
failure category, and time are retained (never the payload or credentials). The workspace keeps up
to 500 recent rejections for 30 days. Correct the webhook/source issue and resend the recording
from Zoom; rejected deliveries cannot be retried from ReplayCue because no source content is stored.
For an accepted call whose temporary recording link expired, use the failed call's guidance in
Imports and send a fresh Zoom delivery if retrying the retained link fails.

Without a transcript, a Zoom recording is one mixed audio track: everything is "Speaker 1" unless
speaker separation is on (`CALLSIGHT_DIARIZATION=pyannote`, see the README).

## Google Meet

Each person connects their own Google account. Every few minutes (`CALLSIGHT_MEET_POLL_S`, default
300) the worker lists meetings from that account that ended in the last 24 hours and imports any
with a finished Meet transcript. Meet's transcript names each speaker, so no audio is downloaded. A
meeting that two connected people attended is imported once.

Needs: a Google Workspace plan that includes Meet transcripts, with transcripts turned on for the
meeting (Meet → Activities → Transcripts, or *Transcribe automatically* in the calendar invite).

Server setup (once, by whoever runs ReplayCue):

1. In [Google Cloud console](https://console.cloud.google.com/), in a project of your Workspace:
   enable the **Google Meet REST API**.
2. **OAuth consent screen**: user type **Internal** (only your organization; no Google review
   needed). Add the scope `https://www.googleapis.com/auth/meetings.space.readonly`.
3. **Credentials → Create OAuth client ID**, type *Web application*, with the authorized redirect URI
   `<CALLSIGHT_PUBLIC_URL>/v1/connectors/google/callback` (Settings shows the exact value).
   Also add `<CALLSIGHT_PUBLIC_URL>/auth/callback`: the same client then gives **Sign in with
   Google** (unless `CALLSIGHT_OIDC_ISSUER` names another provider). Allow your email domain as for
   any sign-in (README → Access control).
4. Set on the API and the worker, then restart:

   ```
   CALLSIGHT_GOOGLE_CLIENT_ID=...
   CALLSIGHT_GOOGLE_CLIENT_SECRET=...
   CALLSIGHT_SECRET_KEY=...   # already required in production; it encrypts the stored Google tokens
   ```

Then each rep opens Settings → Google Meet → **Connect Google Meet** and approves read-only access.
Settings shows when each account was last checked and any error (for example, access removed in
Google: connect again). **Disconnect** deletes the stored token and revokes it at Google; calls
already imported stay.

Changing `CALLSIGHT_SECRET_KEY` makes stored Google tokens unreadable: everyone connects again.

## HubSpot

Imports your HubSpot deals into **Deals**, and when someone links a call to one of them, logs the
call's summary, score and a link back as a note on the HubSpot deal.

1. In HubSpot: **Settings → Integrations → Private apps → Create a private app**, with the scopes
   `crm.objects.deals.read` and `crm.objects.deals.write` (the second is for notes).
2. In ReplayCue, an administrator pastes the app's access token into Settings → HubSpot. ReplayCue
   checks it with HubSpot and stores it encrypted with `CALLSIGHT_SECRET_KEY` (required).
3. **Sync deals now** imports or updates every deal. Run it again to pick up new ones; there is no
   automatic sync yet.

Stages show HubSpot's stage ids (for example `appointmentscheduled`), not your pipeline's labels.
If a note can't be logged, the call stays linked and the call page says why. Changing
`CALLSIGHT_SECRET_KEY` means pasting the token again.

## Writing another connector

A webhook connector implements `parse(body, headers)` and registers under kind `connector`; see
`services/api/src/callsight/connectors.py`. Its secret is stored per organization
(`orgs.connector_secrets`).


Inbound webhook JSON is limited to 2 MiB. Exact retries use the original verified request bytes and return the same call while it remains stored. This is scoped to the workspace and connector. Re-serializing or otherwise changing a payload makes it a new delivery; generic senders should retain the exact signed bytes for retries. Generic signing currently accepts the existing body HMAC without a timestamp. A required signed timestamp would need a coordinated sender migration; use HTTPS, protect the shared secret, and rotate it if exposed.


### Recovering a Zoom import

When the signed delivery contains both the meeting occurrence UUID and recording file ID, retries for that file stay on one import record, even if Zoom changes the download token. If Zoom denies access or the file is missing, the Imports page asks for a fresh source instead of reusing the failed link. A newer valid delivery with a different download URL can requeue that same failed record; it does not override an active or completed job. If Zoom does not deliver again, get an authorized copy from Zoom and import it as a new call. Older imports and deliveries without stable identifiers retain exact-message deduplication, not in-place recovery. ReplayCue does not issue new Zoom credentials or request a provider replay.
