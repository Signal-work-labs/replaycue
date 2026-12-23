# ReplayCue UI design contract

Source: Stitch project `1645203697734062670`, "MIGRATED COPY of Callsight - Conversation Intelligence", fourteen selected HTML references exported via the Google Stitch CLI. The production application uses React and the existing authenticated API, not the generated HTML or scripts.

## Direction contract

**Thesis:** An evidence-first conversation review workspace, with a light neutral canvas and cobalt for primary actions and selected evidence. Familiar tables and forms are the main operating surfaces; an interactive fictional example demonstrates the product on the public page.

**Visual system:** Stitch palette #F8F9FC (canvas), #FFFFFF (surface), #161822 (ink), #4A4E5E (secondary ink), #D8DCE6 (outline), #1A40C2 (primary), #E8ECFF (selection). Red Hat Display for headings, Commissioner for interface text, Reddit Mono for timecodes. Fonts are local variable Latin-subset assets with system fallbacks for other scripts. 6–12 px corners; readable keyboard targets and responsive layouts.

**Behavior:** Existing API calls, token-based invitation acceptance, Google/SSO, review/evidence ownership, connector recovery, analysis, scoring, exports and permission restrictions remain in existing components. No changes to auth or server endpoints; no fake production records.

## Screen map

| Stitch reference | React route | Implementation |
| --- | --- | --- |
| ReplayCue Landing | `#/` signed out | Interactive fictional, browser-local transcript and suggested action; workflow, governance and current fictional screenshot |
| Sign In | `#/signin` | Compact OAuth form with real provider and error/empty/loading states |
| Invitation | `#/accept-invitation?token=…` | Two-step acceptance and existing server token validation |
| Overview | `#/overview` | First-call workflow links, real 30-day metrics, flagged calls, review/import navigation |
| Calls | `#/` signed in | Real search/filters, saved views, add call and permission-gated CSV |
| Call Details | `#/calls/:id` | Transcript first and evidence inspector alongside; existing recording, comments, scorecard, CRM, coaching |
| Review Inbox | `#/reviews` | Actual review ownership/date/status and coaching queue jump |
| Imports & Recovery | `#/imports` | Failed imports grouped before processing/completed on the current page; existing recovery, history and pagination |
| Deals | `#/deals` | Real deal table and create-deal form |
| Deal Details | `#/deals/:id` | Call history and warnings side by side, stacked on small screens |
| Trends | `#/trends` | Actual analytics, date selectors and chart/table controls |
| Audit Log | `#/audit` | Existing workspace audit events and role-restricted navigation |
| Settings | `#/settings` | Grouped jump navigation for actual access, connectors, analysis/coaching and admin maintenance |
| Platform Admin | `#/platform` | Separate role-restricted platform shell, existing workspace/invitation management and audit |

The prototype shows sample API keys, hard-coded tenant names/status counts, tenant suspension/deletion and quota controls. These are not production functionality in the current API. They are deliberately not copied; SSO and the existing permission model are preserved. The new demo is clearly fictional and never saves or calls the backend.

## Fonts and production assets

Variable WOFF2 fonts retrieved from the official Google Fonts CSS service (Commissioner v24, Red Hat Display v21, Reddit Mono v5), bundled through Vite into the existing `/assets` mount. No third-party font requests at runtime. Source font files: `services/web/src/assets/fonts/`. SIL Open Font License notices are in `services/web/public/assets/font-licenses/`, copied with the build. No new npm dependencies or external scripts. The landing screenshot is a synthetic call-detail browser render, not a customer call.

## Validation

Run `npm ci`, `npm test`, `npm run build` in `services/web`, then validate the frontend through the compiled static assets and synthetic API fixtures. Test all 14 routes at 390 and 1440px, verify no document-level horizontal overflow, OAuth link, invitation acceptance, evidence jump, mobile nav, and role separation. Real provider integrations and production data are not exercised by synthetic browser tests. Stack this PR on security PR #76; release only after its upstream security blockers and the combined CI are resolved.
