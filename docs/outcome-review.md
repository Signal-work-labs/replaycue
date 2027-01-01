# Evidence-first outcome review

On a completed call, the new Outcomes tab groups possible decision wording and
follow-up wording from the same already-authorized transcript response. It is a
bounded English literal-phrase scan (first 40 matches per kind, full match counts),
not a model-generated or certified list of decisions, participants, assignments,
due dates, or completed work. Unclear audio is not filled in. A partial transcript
or unverified speaker remains explicitly marked; no speaker-specific feature is
restored. No result is not evidence that nothing happened.

Each cue stores the existing segment ID, exact start time and exact matching
phrase in the response. The UI verifies all three against the current transcript
before displaying a source link, highlights the literal phrase in the excerpt,
and jumps to the source line and recording timestamp (if available). A reviewer
can write a confirmed note through the **existing** workspace comment controls;
this is deliberately an explicit user action, not an automatic comment or task.
Comments retain their existing workspace visibility and permissions. Unsubmitted
comments are not transferred between evidence selections or call contexts.

No schema migration, external model call, ingestion job, automatic action, or new
permission is introduced. The existing call GET authorization is preserved and
its transcript response now explicitly uses `Cache-Control: private, no-store`.
The existing locally bundled Stitch fonts remain; unused Google Fonts stylesheet
and preconnect links are removed to avoid third-party browser traffic.

## Verification (synthetic local only)

* Existing and new frontend tests: 28 passed; TypeScript and production Vite
  build passed. The checked-in generated static assets are rebuilt from those
  same source files and existing lockfile. No new application dependency.
* API suite with a fresh isolated loopback PostgreSQL 15 + pgvector database:
  221 tests passed, 13 optional/integration tests skipped, 8 subtests passed.
  The new cue/access tests exercise the actual authorized call route, read-only
  and import key scopes, cross-organization and unsigned denial, exact cue
  timestamps, partial/unverified output and output bounds. All tests use
  synthetic transcript records.
* Actual Chrome + built app + real HTTP API and synthetic Postgres, at 390, 768,
  1024 and 1440 CSS pixels: literal cue filtering, exact 17.375-second source
  seek, focus on source line, no horizontal overflow, no script errors and
  zero external browser requests. Generated silent WAV data was supplied by a
  bounded in-memory object storage adapter (no real S3/MinIO verification),
  preserving the actual app authorization and byte-range streaming route.
  Separate contexts verified cross-org and unsigned call/recording denial,
  missing recording/empty cues, private no-store response, byte range accuracy,
  and no automatic comments created. No private or production recording used.

This draft is stacked on the held secure-runtime #102 branch. It does not prove
transcription or overlap quality, change the release gate, or authorize merge,
deployment, or restart of the paused ReplayCue worker.
