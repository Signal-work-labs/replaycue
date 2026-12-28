import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, expect, it, vi } from "vitest";
import App from "./App";

afterEach(() => vi.restoreAllMocks());

it("reopens the transcript and focuses the cited line even when a search hid it", async () => {
  window.location.hash = "#/calls/fixture";
  const text = "The annual commitment is the sticking point.";
  const segment = { id: 1, start_s: 462, speaker: "Prospect", text };
  const mockData: Record<string, unknown> = {
    "/auth/me": { actor: "key:fixture", org_id: "fixture", admin: false, semantic_search: false },
    "/health": { status: "ok", version: "0.7.0" },
    "/v1/deals": [],
    "/v1/calls/fixture": {
      id: "fixture", call_id: "Discovery call", source: "text", status: "done",
      duration_s: 489, created_at: "2026-12-01T10:00:00Z", recording_link: null,
      comments: [], trackers: [], segments: [segment], speakers: ["Prospect"],
      summary: "Discussed contract length.", stats: null, talk_share: null, deal: null,
      insights: [{ title: "Contract commitment", kind: "pricing_objection", severity: "high",
        evidence: [{ segment_id: 1, speaker: segment.speaker, start_s: segment.start_s, quote: text }] }],
    },
  };
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => new Response(
    JSON.stringify(mockData[String(input)] ?? {}), {
      status: String(input) in mockData ? 200 : 404,
      headers: { "content-type": "application/json" },
    },
  ));

  render(<App />);
  const user = userEvent.setup();
  const rail = await screen.findByRole("complementary", { name: "Insights and comments" });
  const evidence = within(rail).getByRole("button", { name: "Jump to 07:42, Prospect" });
  expect(evidence).toHaveAccessibleDescription(`“${text}”`);
  const stage = screen.getByRole("region", { name: "Recording and transcript" });
  const search = within(stage).getByRole("searchbox", { name: "Search within transcript" });
  await user.type(search, "a phrase that is not in the call");
  expect(screen.getByText(/No transcript lines match/)).toBeVisible();
  await user.click(screen.getByRole("button", { name: "Summary" }));

  evidence.focus();
  await user.keyboard("{Enter}");
  expect(search).toHaveValue("");
  expect(screen.getByRole("button", { name: "Transcript" })).toHaveAttribute("aria-pressed", "true");
  expect(screen.getByText(text).closest(".seg-card")).toHaveFocus();

  await user.click(screen.getByRole("button", { name: "Expand transcript" }));
  expect(screen.queryByRole("complementary", { name: "Insights and comments" })).not.toBeInTheDocument();
  expect(search).toBeVisible();
  await user.type(search, "missing");
  expect(screen.getByText(/No transcript lines match/)).toBeVisible();
});

it("does not present unverified native recording speakers as real participants or reps", async () => {
  window.location.hash = "#/calls/unverified";
  const responses: Record<string, unknown> = {
    "/auth/me": { actor: "key:fixture", org_id: "fixture", admin: true, semantic_search: false },
    "/health": { status: "ok", version: "0.8.0" }, "/v1/deals": [],
    "/v1/calls/unverified": {
      id: "unverified", call_id: "Public sample", source: "upload", status: "done", duration_s: 20,
      created_at: "2026-12-26T10:00:00Z", has_recording: true, recording_link: "/recording",
      rep_speaker: null, speaker_attribution: "unverified", speakers: ["Unverified speaker"],
      segments: [{id: 0, start_s: 1, speaker: "Unverified speaker", text: "Review the original audio."}],
      stats: { speaker_attribution: "unverified" }, talk_share: {}, summary: "Transcription complete.",
      comments: [], trackers: [], insights: [], deal: null,
    },
  };
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => new Response(JSON.stringify(responses[String(input)] ?? {}), {
    status: String(input) in responses ? 200 : 404, headers: { "content-type": "application/json" },
  }));
  render(<App />);
  expect(await screen.findByText(/Speaker identities are unverified/)).toBeVisible();
  expect(screen.getByText("Review the original audio.")).toBeVisible();
  expect(screen.queryByText("Primary rep")).not.toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Draft follow-up email" })).not.toBeInTheDocument();
  expect(screen.queryByRole("region", { name: "Speaker timeline" })).not.toBeInTheDocument();
  expect(screen.queryByRole("heading", { name: /Call score/ })).not.toBeInTheDocument();
});

it("shows partial transcripts with timestamped unclear-audio markers without inventing spoken text", async () => {
  window.location.hash = "#/calls/partial";
  const responses: Record<string, unknown> = {
    "/auth/me": { actor: "key:fixture", org_id: "fixture", admin: true, semantic_search: false },
    "/health": { status: "ok", version: "0.8.0" }, "/v1/deals": [],
    "/v1/calls/partial": {
      id: "partial", call_id: "Partial sample", source: "upload", status: "done", duration_s: 100,
      created_at: "2026-12-26T10:00:00Z", has_recording: true, recording_link: "/recording",
      rep_speaker: null, speaker_attribution: "unverified", transcription_status: "partial",
      unclear_audio: [{start_s: 62.022, end_s: 62.842}], speakers: ["Unverified speaker"],
      segments: [{id:0,start_s:1,speaker:"Unverified speaker",text:"First confident line"},
                 {id:1,start_s:70,speaker:"Unverified speaker",text:"Last confident line"}],
      stats: {speaker_attribution:"unverified",transcription_status:"partial"}, talk_share:{}, summary:"Partial transcript.",
      comments:[],trackers:[],insights:[],deal:null,
    },
  };
  vi.spyOn(globalThis,"fetch").mockImplementation(async input=>new Response(JSON.stringify(responses[String(input)]??{}),{
    status:String(input) in responses?200:404,headers:{"content-type":"application/json"},
  }));
  render(<App />);
  expect(await screen.findByText("Partial transcript", {exact:true})).toBeVisible();
  expect(screen.getByText("First confident line")).toBeVisible();
  expect(screen.getByText("Last confident line")).toBeVisible();
  expect(screen.getByText("[Untranscribed interval — listen to the recording]")).toBeVisible();
  expect(screen.getByRole("button",{name:/Listen to unclear audio at 01:02\.022/})).toBeVisible();
  expect(screen.queryByText("Transcription complete.")).not.toBeInTheDocument();
});
