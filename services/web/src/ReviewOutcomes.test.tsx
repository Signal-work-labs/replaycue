import { render, screen, within, fireEvent } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, expect, it, vi } from "vitest";
import App from "./App";

const segments = [
  { id: 3, start_s: 4.25, speaker: "Unverified speaker", text: "We agreed to a pilot." },
  { id: 9, start_s: 17.375, speaker: "Unverified speaker", text: "I will send the next draft." },
  { id: 11, start_s: 90, speaker: "Unverified speaker", text: "Thanks." },
];
const decision = { kind: "decision", segment_id: 3, start_s: 4.25, phrase: "We agreed to" };
const action = { kind: "follow_up", segment_id: 9, start_s: 17.375, phrase: "I will send" };
const callBase = { id: "review", call_id: "Synthetic review", source: "upload", status: "done", duration_s: 100,
  created_at: "2026-12-26T10:00:00Z", rep_speaker: null, speaker_attribution: "unverified", transcription_status: "partial",
  unclear_audio: [{start_s: 7.1, end_s: 8.3}], speakers: ["Unverified speaker"], segments,
  has_recording: true, recording_link: "/synthetic-audio", comments: [], trackers: [], insights: [], stats: null,
  talk_share: {}, summary: "Partial transcript.", deal: null,
  review_cues: { cues: [decision, action], counts: {decision: 1, follow_up: 1}, limit_per_kind: 40 } };

function setupCall(overrides: Record<string, unknown> = {}, code = 200) {
  window.location.hash = "#/calls/review";
  const responses: Record<string, unknown> = {
    "/auth/me": { actor: "user:fixture@example.test", org_id: "fixture", admin: false, semantic_search: false },
    "/health": { status: "ok", version: "0.8.0" }, "/v1/deals": [],
    "/v1/calls/review": { ...callBase, ...overrides },
  };
  const fetch = vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => new Response(
    JSON.stringify(String(input) === "/v1/calls/review" && code !== 200 ? { detail: "Call not found" } : responses[String(input)] ?? {}),
    { status: String(input) === "/v1/calls/review" ? code : String(input) in responses ? 200 : 404, headers: { "content-type": "application/json" } },
  ));
  const user = userEvent.setup();
  const rendered = render(<App />);
  return { user, fetch, ...rendered };
}

afterEach(() => vi.restoreAllMocks());

it("reviews literal wording, filters it, clears transcript search, and seeks the original recording exactly", async () => {
  const play = vi.spyOn(HTMLMediaElement.prototype, "play").mockResolvedValue(undefined);
  const { user, container, fetch } = setupCall();
  const stage = await screen.findByRole("region", { name: "Recording and transcript" });
  await user.type(within(stage).getByRole("searchbox", { name: "Search within transcript" }), "irrelevant search");
  await user.click(within(stage).getByRole("button", { name: "Outcomes" }));
  const outcomes = within(stage).getByRole("region", { name: "Decisions and follow-ups" });
  expect(within(outcomes).getByText(/not confirmed outcomes or assigned tasks/)).toBeVisible();
  expect(within(outcomes).getByText(/Partial transcript: unclear audio is excluded/)).toBeVisible();
  expect(within(outcomes).getByText(/No participant, owner, or assignee is inferred/)).toBeVisible();
  await user.click(within(outcomes).getByRole("button", { name: "Follow-ups 1" }));
  expect(within(outcomes).queryByText("We agreed to")).not.toBeInTheDocument();
  await user.type(within(outcomes).getByRole("searchbox"), "missing");
  expect(within(outcomes).getByText(/No available review passages/)).toBeVisible();
  await user.click(within(outcomes).getByRole("button", { name: "Clear filters" }));
  await user.click(within(outcomes).getByRole("button", { name: "Listen and review at 00:17.375" }));
  const audio = container.querySelector("audio")!;
  expect(audio.currentTime).toBe(17.375);
  Object.defineProperty(audio, "duration", { value: 100 });
  fireEvent.loadedMetadata(audio);
  expect(audio.currentTime).toBe(17.375);
  expect(play).toHaveBeenCalled();
  expect(within(stage).getByRole("searchbox", { name: "Search within transcript" })).toHaveValue("");
  expect(within(stage).getByText(segments[1].text).closest(".seg-card")).toHaveFocus();
  expect(within(stage).getByRole("textbox", { name: "Comment" })).toHaveValue("");
  expect(fetch.mock.calls.every(([, options]) => !options?.method || options.method === "GET")).toBe(true);
});

it("does not link stale evidence or claim missing audio; empty cues remain honest", async () => {
  const { user } = setupCall({ recording_link: null, has_recording: false, review_cues: {
    cues: [{...decision, phrase: "Invented evidence"}, action], counts: {decision: 1, follow_up: 1}, limit_per_kind: 40 } });
  const stage = await screen.findByRole("region", { name: "Recording and transcript" });
  await user.click(within(stage).getByRole("button", { name: "Outcomes" }));
  const outcomes = within(stage).getByRole("region", { name: "Decisions and follow-ups" });
  expect(within(outcomes).getByRole("alert")).toHaveTextContent(/no longer match/);
  expect(within(outcomes).queryByText("Invented evidence")).not.toBeInTheDocument();
  expect(within(outcomes).getByText(/No recording available/)).toBeVisible();
  expect(within(outcomes).queryByRole("button", { name: /Listen and review/ })).not.toBeInTheDocument();
  await user.click(within(outcomes).getByRole("button", { name: "Review transcript line at 00:17.375" }));
  expect(within(stage).getByText(segments[1].text).closest(".seg-card")).toHaveFocus();
});

it("shows a real empty state, not a no-outcomes assertion", async () => {
  const { user } = setupCall({ review_cues: { cues: [], counts: { decision: 0, follow_up: 0 }, limit_per_kind: 40 } });
  const stage = await screen.findByRole("region", { name: "Recording and transcript" });
  await user.click(within(stage).getByRole("button", { name: "Outcomes" }));
  expect(within(stage).getByText(/That does not mean no outcomes occurred/)).toBeVisible();
});

it("does not render outcomes for denied call access", async () => {
  setupCall({}, 404);
  expect(await screen.findByRole("alert")).toHaveTextContent("Call not found");
  expect(screen.queryByRole("region", { name: "Decisions and follow-ups" })).not.toBeInTheDocument();
});

it("keeps an unsaved workspace comment bound to its selected evidence instead of moving it", async () => {
  const { user, fetch } = setupCall({ recording_link: null, has_recording: false });
  const stage = await screen.findByRole("region", { name: "Recording and transcript" });
  const open = async () => {
    await user.click(within(stage).getByRole("button", { name: "Outcomes" }));
    return within(stage).getByRole("region", { name: "Decisions and follow-ups" });
  };
  let outcomes = await open();
  await user.click(within(outcomes).getByRole("button", { name: "Review transcript line at 00:04.250" }));
  await user.type(within(stage).getByRole("textbox", { name: "Comment" }), "Unsubmitted note for the decision");
  outcomes = await open();
  await user.click(within(outcomes).getByRole("button", { name: "Review transcript line at 00:17.375" }));
  expect(within(stage).getByText(/Save or clear the unsaved comment/)).toBeVisible();
  expect(within(stage).getByRole("textbox", { name: "Comment" })).toHaveValue("Unsubmitted note for the decision");
  expect(within(stage).getByText(segments[0].text).closest(".seg-card")).toHaveClass("picked");
  expect(within(stage).getByText(segments[1].text).closest(".seg-card")).not.toHaveClass("picked");
  expect(fetch.mock.calls.every(([, options]) => !options?.method || options.method === "GET")).toBe(true);
});
