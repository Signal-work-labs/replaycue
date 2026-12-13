# ReplayCue Product Roadmap

This roadmap focuses ReplayCue on a clear job: help a sales team find important moments in its calls, review them with evidence, and turn that review into better rep behavior. It is ordered by trust and workflow value, not by feature count. Dates are intentionally omitted until the pilot work establishes team capacity and demand.

## Product direction

ReplayCue should be the self-hostable, evidence-first call coaching workspace for teams that want control over their recordings, models, and deployment. Its advantage should come from transparent findings tied to the transcript, flexible analysis choices, and a complete review-to-coaching workflow.

The market scan found two useful comparison groups:

- **Closest self-hosted alternatives:** [Sales Coach](https://github.com/Yz613/Sales-Coach) has custom rubrics, coaching notes, clips, deal tracking, and integrations. [Playcall](https://github.com/Dphenomenal101/playcall) is an early open-source project focused on scoring calls against a playbook and buyer context.
- **Hosted product benchmarks:** [Gong](https://help.gong.io/docs), [Avoma](https://help.avoma.com/get-started-with-avoma), [Fathom](https://help.fathom.video/en/articles/7906049), and [Fireflies](https://guide.fireflies.ai/articles/2608597716-understand-fireflies-analytics-and-conversation-intelligence) show mature workflows for coaching, search, scorecards, and team analytics. These are benchmarks for user outcomes, not a list ReplayCue should reproduce wholesale.

## What exists today

ReplayCue already supports call imports and audio processing, transcript search, evidence-linked findings, review assignments and completion, personal and workspace-shared call views, comments and playable clip links, fixed scorecard criteria with adjustable weights, trackers, trends, deals, and HubSpot/Zoom/Google Meet connectors. Authentication is invite-only Google sign-in, with workspace roles and audit logging.

Important limits: most analysis quality measurements use synthetic calls; the three external connectors have not been verified against live accounts; the current release has one custom workspace playbook, while call-type and deal-stage assignment remain open; clips are links rather than managed collections; and Q&A across calls is not available.

## Roadmap

| Order | Initiative | User gap and outcome | Scope and completion checks | Status |
| --- | --- | --- | --- | --- |
| 0 | Validate quality and integrations | Teams need confidence that analysis is useful on their real calls and that connected sources work outside fixtures. | Run the [pilot](first-pilot.md) with approved, de-identified calls. Measure review time, useful findings, missed material risks, and false alerts. Verify Zoom, Google Meet, and HubSpot against live test accounts; document setup, failures, and recovery. Keep the labelled eval set and publish the results. | Next |
| 1 | Reliable import operations | Admins need to see why a call did not arrive or finish and know how to recover it. | Show safe, org-scoped rejection reasons for authenticated connector deliveries that fail before call creation; retain retry/requeue history for accepted calls; make expired provider-link recovery clear. Do not retain rejected request bodies or secrets. Completion: admins can diagnose and recover expected failure cases from Imports, and failure records cannot cross workspace boundaries. | In progress: authenticated connector rejection history is implemented; expired provider-link recovery remains open |
| 2 | Team playbooks and custom scorecards | Teams need to evaluate the behaviors they coach, not only a generic set of weighted metrics. | Let admins create named rubrics for call types or deal stages, define criteria and scoring guidance, preview against existing calls, publish versions, and preserve the rubric version used for each score. Show transcript evidence for every criterion and support a human review/correction. Completion: a manager can configure a playbook, apply it to calls, and audit why each score was given. | In progress: one workspace-wide playbook is built; call-type and deal-stage assignment remain open |
| 3 | Close the coaching loop | A score is useful when it leads to specific, trackable practice. | From a reviewed criterion, create an assigned coaching action with due date and status; let a rep acknowledge or respond; let a manager mark it complete. Add a rep-level view of completed reviews and score movement over time, with rubric-version context. Completion: managers can follow an evidence-backed observation through assignment to outcome. | Planned; depends on 2 |
| 4 | Clip library and playlists | Teams need to reuse good examples and teachable moments without searching old calls. | Save a transcript/audio range as a named clip, add context and tags, and organize clips into workspace playlists for onboarding or coaching. Respect call permissions and retention; removing a call must not leave a broken or unauthorized clip. Completion: a manager can build and share a playlist and open each clip at its cited moment. | Planned |
| 5 | Evidence-linked Q&A across calls | Users need answers to questions that span many calls without reading every transcript. | Ask questions within the current workspace, retrieve relevant transcript passages, and cite call, speaker, and timestamp for each answer. Provide links back to the evidence and say when evidence is insufficient. Reuse semantic search, enforce workspace access, and allow self-hosters to choose/configure the model. Completion: an evaluation set checks citation correctness, answer support, access isolation, and abstention. | Planned |
| 6 | CRM workflow and broader source coverage | Teams need call context to stay connected to the deal and existing recording tools. | Stabilize HubSpot deal mapping and incremental sync, show sync state/errors, and add a review step before CRM writes where appropriate. Reassess Salesforce and additional sources (such as dialers or transcript providers) using pilot demand and connector maintenance cost. Completion: a linked call can be traced to its CRM record and sync failures can be repaired without duplicating data. | Planned; live connector validation comes first |
| 7 | Language-aware analysis | Multilingual teams need reliable findings and review in the languages they use. | Detect call language, preserve original transcript, and validate transcription, rules, summaries, search, and scorecards separately for each supported language. Add languages only when evaluation data and quality thresholds exist. Completion: per-language quality results are published and the UI clearly identifies unsupported or low-confidence analysis. | Later; requires evaluation data |
| 8 | Recording governance controls | Organizations need to apply their consent, privacy, and retention policies consistently. | Evaluate source-specific retention, configurable redaction before analysis/export, and clearer consent metadata. Define threat model and deployment requirements before adding controls. Completion: policy behavior is documented, auditable, and covered for original audio, transcripts, derived insights, and exports. | Later; requires user and jurisdiction input |

The current implementation details for workspace playbooks are in [playbooks.md](playbooks.md).
## Supporting work

- **Analysis quality:** improve weak areas in the current labelled evaluation, especially pricing recall and authority objections, and add examples for need objections before enabling new behavior by default.
- **Operational readiness:** keep deployment, backup/restore, upgrades, access control, and data deletion reliable as the feature set grows.
- **Search scale:** consider approximate-nearest-neighbour indexing when real workspace sizes show the current semantic search path needs it; do not optimize for an assumed volume.
- **Accessibility and usability:** preserve keyboard access, responsive layouts, clear empty/error states, and understandable setup paths in each initiative.

## How we will prioritize

1. Trust and recovery before breadth: validate analysis and connectors, then make failures diagnosable.
2. Finish the core manager workflow: configurable criteria, evidence review, coaching action, and follow-up.
3. Add discovery and reuse: clips/playlists and then cross-call Q&A, with citations and access controls built in.
4. Expand integrations and languages when pilot evidence supports the investment.

Success measures should be set from the pilot baseline. Candidate measures are time to review a call, share of findings managers mark useful, material issues missed, time to diagnose/recover a failed import, completed coaching actions, and scorecard evidence agreement between model and reviewer. These are proposed measures, not current results.

## Open decisions

- Which team and call types should the first custom playbook support?
- Which providers and deployments are present in the pilot, and which integrations should be supported first?
- What reviewer correction workflow is appropriate for scorecards: override a criterion, annotate it, or both?
- Which privacy/consent requirements apply to the first target markets?
- What evidence from pilots would justify adding hosted services or commercial-only features?
