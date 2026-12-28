import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import App from "./App";

function jsonResponse(data: unknown, status = 200): Response {
  return new Response(JSON.stringify(data), {
    status,
    headers: { "content-type": "application/json" },
  });
}

describe("ReplayCue React UI", () => {
  beforeEach(() => {
    localStorage.clear();
    window.location.hash = "#/";
    vi.restoreAllMocks();
  });

  it("shows only fictional public previews and keeps workspace pages behind sign-in", async () => {
    const fetchMock = vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const url = String(input);
      if (url === "/health") return jsonResponse({ status: "ok", version: "0.8.0" });
      if (url === "/auth/config") return jsonResponse({ sso: true, google: true });
      return jsonResponse({ detail: "Unauthorized" }, 401);
    });
    render(<App />);

    expect(await screen.findByRole("heading", { name: "Every call. More context." })).toBeVisible();
    const previewLinks = screen.getAllByRole("link", { name: /Open full-size fictional/ });
    expect(previewLinks).toHaveLength(3);
    for (const link of previewLinks) {
      const image = within(link).getByRole("img");
      expect(image).toHaveAttribute("loading", "lazy");
      expect(image.getAttribute("src")).toMatch(/^\/images\/replaycue-demo-.+\.jpg$/);
      expect(link).toHaveAttribute("href", image.getAttribute("src"));
    }
    expect(screen.getByText("Fictional transcript excerpt")).toBeVisible();
    expect(screen.getByRole("link", { name: "Sign in to your workspace" })).toHaveAttribute("href", "#/signin");
    await userEvent.click(screen.getByRole("link", { name: "Sign in to your workspace" }));
    expect(await screen.findByRole("heading", { name: "Sign in to ReplayCue" })).toBeVisible();
    expect(fetchMock.mock.calls.some(([url]) => String(url).startsWith("/v1/"))).toBe(false);
  });

  it("offers Google sign-in for invited workspace accounts", async () => {
    window.location.hash = "#/signin";
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url === "/health") return jsonResponse({ status: "ok", version: "0.7.0" });
      if (url === "/auth/config") return jsonResponse({ sso: true, google: true });
      if (url === "/auth/platform-me") return jsonResponse({ detail: "Unauthorized" }, 401);
      if (url === "/auth/me") return jsonResponse({ detail: "Unauthorized" }, 401);
      return jsonResponse({}, 404);
    });

    render(<App />);

    expect(await screen.findByRole("heading", { name: "Sign in to ReplayCue" })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "ReplayCue" })).toHaveAttribute("href", "#/");
    expect(await screen.findByRole("link", { name: "Continue with Google" })).toHaveAttribute("href", "/auth/login");
    expect(screen.getByText(/Use the account that received your invitation/)).toBeVisible();
    expect(screen.queryByText(/platform admin/i)).not.toBeInTheDocument();
    await userEvent.click(screen.getByText("Trouble signing in?"));
    expect(screen.getByText(/Check which email address you selected/)).toBeVisible();
    expect(screen.queryByRole("textbox")).not.toBeInTheDocument();
    expect(localStorage.getItem("callsight.apiKey")).toBeNull();
  });

  it("keeps an invitation error visible and distinguishes unavailable sign-in", async () => {
    window.location.hash = "#/signin?error=This%20account%20has%20no%20invitation";
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      if (String(input) === "/health") return jsonResponse({ status: "ok", version: "0.7.0" });
      if (String(input) === "/auth/config") return jsonResponse({ sso: false, google: false });
      return jsonResponse({ detail: "Unauthorized" }, 401);
    });

    render(<App />);

    expect(await screen.findByRole("alert")).toHaveTextContent("This account has no invitation");
    expect(await screen.findByText(/Sign-in isn’t configured/)).toBeVisible();
    expect(screen.queryByRole("link", { name: "Continue with Google" })).not.toBeInTheDocument();
  });


  it("lets anonymous visitors try the fictional evidence demo without creating a call or API key", async () => {
    const fetchMock = vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      if (String(input) === "/health") return jsonResponse({ status: "ok", version: "0.8.0" });
      return jsonResponse({ detail: "Unauthorized" }, 401);
    });
    render(<App />);
    expect(await screen.findByRole("heading", { name: "Every call. More context." })).toBeVisible();
    expect(screen.getByText(/automatic speaker labels are unavailable/)).toBeVisible();
    await userEvent.click(screen.getByText("Try a fictional evidence review"));
    const demo = screen.getByRole("region", {name:"First-call demo"});
    const quote = within(demo).getByRole("button", {name:/Rep.*12:48/});
    await userEvent.click(quote);
    expect(quote).toHaveAttribute("aria-pressed","true");
    expect(within(demo).getByText("Send the agreed pricing breakdown by tomorrow.")).toBeVisible();
    expect(fetchMock.mock.calls.some(([input, init]) => String(input).startsWith("/v1/") || (init?.method && init.method !== "GET"))).toBe(false);
    expect(localStorage.getItem("callsight.apiKey")).toBeNull();
  });

  it("preserves the invitation acceptance flow with an actual supplied token", async () => {
    window.location.hash = "#/accept-invitation?token=synthetic-invite";
    const fetchMock = vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const url = String(input);
      if (url === "/health") return jsonResponse({ status: "ok", version: "0.8.0" });
      if (url === "/auth/invitations/accept") return jsonResponse({accepted:true});
      return jsonResponse({detail:"Unauthorized"},401);
    });
    render(<App />);
    expect(await screen.findByRole("heading", {name:"Accept your ReplayCue invitation"})).toBeVisible();
    await userEvent.click(screen.getByRole("button", {name:"Accept invitation"}));
    expect(await screen.findByRole("heading",{name:"Invitation accepted"})).toBeVisible();
    expect(fetchMock.mock.calls.find(([input]) => String(input)==="/auth/invitations/accept")?.[1]?.body).toBe(JSON.stringify({token:"synthetic-invite"}));
    expect(screen.getByRole("link",{name:"Continue with Google"})).toHaveAttribute("href","/auth/login");
  });

  it("does not expose the platform administration screen or API to a workspace admin", async () => {
    window.location.hash = "#/platform";
    const fetchMock = vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const url = String(input);
      if (url === "/health") return jsonResponse({status:"ok",version:"0.8.0"});
      if (url === "/auth/me") return jsonResponse({actor:"user:workspace@example.test",org_id:"workspace-1",admin:true,semantic_search:false});
      if (url.startsWith("/v1/trends")) return jsonResponse({totals:{calls:0,avg_score:null,calls_without_next_step:0,calls_with_high:0},weekly:[],needs_attention:[]});
      if (url.startsWith("/v1/calls")) return jsonResponse([]);
      return jsonResponse({},404);
    });
    render(<App />);
    expect(await screen.findByRole("heading",{name:"Overview"})).toBeVisible();
    expect(screen.queryByRole("link",{name:"Platform admin"})).not.toBeInTheDocument();
    expect(fetchMock.mock.calls.some(([input])=>String(input).startsWith("/v1/platform/"))).toBe(false);
  });
  it("shows overview metrics, links to flagged calls, and opens the add call form", async () => {
    window.location.hash = "#/overview";
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const url = String(input);
      if (url === "/health") return jsonResponse({ status: "ok", version: "0.7.0" });
      if (url === "/auth/me") {
        return jsonResponse({ actor: "key:dev", org_id: "org-1", admin: true, semantic_search: false });
      }
      if (url === "/v1/trends?days=30") {
        return jsonResponse({
          totals: { calls: 1, avg_score: 82, calls_without_next_step: 1, calls_with_high: 1 },
          weekly: [{ week: "2026-11-30", calls: 1, calls_with_high: 1 }],
          needs_attention: [{ id: "c1", external_id: "Acme renewal", high_count: 1, medium_count: 0 }],
        });
      }
      if (url === "/v1/calls?limit=6" || url === "/v1/calls?limit=200") {
        return jsonResponse([{
          id: "c1", external_id: "Acme renewal", source: "text", status: "done", score: 82,
          created_at: "2026-12-01T10:00:00Z", high_count: 1, medium_count: 0, insight_count: 1,
        }]);
      }
      return jsonResponse({}, 404);
    });

    render(<App />);

    const attention = await screen.findByRole("region", { name: "Needs attention" });
    expect(within(attention).getByRole("link", { name: "Acme renewal" })).toHaveAttribute("href", "#/calls/c1");
    expect(within(screen.getByRole("region", { name: "Recent calls table" })).getByText("82")).toBeVisible();
    expect(screen.getByRole("link", { name: "Overview" })).toHaveAttribute("aria-current", "page");

    await userEvent.click(screen.getByRole("link", { name: "+ Add a call" }));
    expect(await screen.findByRole("tab", { name: "Paste a transcript" })).toBeVisible();
    await userEvent.click(screen.getByRole("button", { name: "Close" }));
    expect(screen.queryByRole("tab", { name: "Paste a transcript" })).not.toBeInTheDocument();
  });

  it("remembers named call filters in this browser and keeps them scoped to the signed-in account", async () => {
    let orgId = "views-org-1";
    const fetchMock = vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const url = String(input);
      if (url === "/health") return jsonResponse({ status: "ok", version: "0.7.0" });
      if (url === "/auth/me") {
        return jsonResponse({ actor: "key:dev", org_id: orgId, admin: false, semantic_search: false });
      }
      if (url.startsWith("/v1/calls?")) {
        return jsonResponse([{
          id: "c1", external_id: "Acme renewal", source: "text", status: "done", score: 82,
          created_at: "2026-12-01T10:00:00Z", high_count: 0, medium_count: 0, insight_count: 0,
        }]);
      }
      return jsonResponse({}, 404);
    });

    const first = render(<App />);
    const search = await screen.findByRole("searchbox", { name: "Search calls" });
    await userEvent.type(search, "renewal");
    await userEvent.selectOptions(screen.getByLabelText("Filter by status"), "done");
    await userEvent.click(screen.getByText("Saved views", { selector: "summary" }));
    await userEvent.type(screen.getByLabelText("New view name"), "Completed renewals");
    await userEvent.click(screen.getByRole("button", { name: "Save current filters" }));
    expect(screen.getByRole("option", { name: "Completed renewals" })).toBeInTheDocument();

    const accountStorage = localStorage.getItem('callsight.callViews.["views-org-1","key:dev"]');
    expect(accountStorage).toContain('"status":"done"');
    first.unmount();

    const returning = render(<App />);
    await userEvent.click(await screen.findByText("Saved views (1)", { selector: "summary" }));
    await userEvent.clear(screen.getByRole("searchbox", { name: "Search calls" }));
    await userEvent.selectOptions(screen.getByLabelText("Filter by status"), "failed");
    await userEvent.selectOptions(screen.getByLabelText("Saved call view"), "Completed renewals");
    fetchMock.mockClear();
    await userEvent.click(screen.getByRole("button", { name: "Apply view" }));
    expect(screen.getByRole("searchbox", { name: "Search calls" })).toHaveValue("renewal");
    expect(screen.getByLabelText("Filter by status")).toHaveValue("done");
    expect(fetchMock).toHaveBeenCalledWith(
      "/v1/calls?limit=200&q=renewal&status=done",
      expect.anything(),
    );
    returning.unmount();

    orgId = "views-org-2";
    render(<App />);
    await userEvent.click(await screen.findByText("Saved views", { selector: "summary" }));
    expect(screen.queryByRole("option", { name: "Completed renewals" })).not.toBeInTheDocument();
    expect(screen.getByRole("searchbox", { name: "Search calls" })).toHaveValue("");
  });

  it("saves review ownership and moves a completed review to the reviewed queue", async () => {
    window.location.hash = "#/reviews";
    const call = {
      id: "review-c1", external_id: "Renewal review", created_at: "2026-12-01T10:00:00Z",
      assignee: null as string | null, due_on: null as string | null, reviewed_at: null as string | null,
      reviewed_by: null as string | null, high_count: 1, medium_count: 0,
    };
    const fetchMock = vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      const url = String(input);
      if (url === "/health") return jsonResponse({ status: "ok", version: "0.7.0" });
      if (url === "/auth/me") {
        return jsonResponse({ actor: "key:dev", org_id: "org-1", admin: false, semantic_search: false });
      }
      if (url.startsWith("/v1/reviews?")) {
        const reviewedView = url.includes("view=reviewed");
        return jsonResponse({
          calls: Boolean(call.reviewed_at) === reviewedView ? [call] : [],
          assignees: ["key:dev"], has_more: false,
        });
      }
      if (url === "/v1/calls/review-c1/review" && init?.method === "PATCH") {
        const update = JSON.parse(String(init.body));
        if ("assignee" in update) call.assignee = update.assignee;
        if ("due_on" in update) call.due_on = update.due_on;
        if (update.reviewed) {
          call.reviewed_at = "2026-12-02T10:00:00Z";
          call.reviewed_by = "key:dev";
        }
        return jsonResponse(call);
      }
      return jsonResponse({}, 404);
    });

    render(<App />);
    const row = await screen.findByRole("article", { name: "Renewal review" });
    expect(within(row).getByRole("link", { name: "Renewal review" })).toHaveAttribute("href", "#/calls/review-c1");
    await userEvent.selectOptions(within(row).getByLabelText("Assigned to"), "key:dev");
    await userEvent.type(within(row).getByLabelText("Follow-up date"), "2026-12-10");
    await userEvent.click(within(row).getByRole("button", { name: "Save details" }));
    expect(fetchMock).toHaveBeenCalledWith("/v1/calls/review-c1/review", expect.objectContaining({
      method: "PATCH", body: JSON.stringify({ assignee: "key:dev", due_on: "2026-12-10" }),
    }));
    await waitFor(() => expect(row).not.toBeInTheDocument());
    const savedRow = screen.getByRole("article", { name: "Renewal review" });
    expect(within(savedRow).getByLabelText("Assigned to")).toHaveValue("key:dev");
    expect(within(savedRow).getByLabelText("Follow-up date")).toHaveValue("2026-12-10");
    await userEvent.click(within(savedRow).getByRole("button", { name: "Mark reviewed" }));
    expect(await screen.findByText("No calls are waiting for review.")).toBeVisible();
    await userEvent.click(screen.getByRole("button", { name: /^Reviewed$/ }));
    expect(await screen.findByRole("button", { name: "Reopen review" })).toBeVisible();
  });

  it("shows import failures and requeues the existing call from the imports page", async () => {
    window.location.hash = "#/imports";
    let status = "failed";
    const fetchMock = vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      const url = String(input);
      if (url === "/health") return jsonResponse({ status: "ok", version: "0.7.0" });
      if (url === "/auth/me") {
        return jsonResponse({ actor: "key:dev", org_id: "org-1", admin: false, semantic_search: false });
      }
      if (url.startsWith("/v1/imports?")) {
        return jsonResponse({
          imports: [{
            id: "call-1", external_id: "Renewal recording", source: "zoom", status,
            created_at: "2026-12-01T10:00:00Z", failure_code: "source_unavailable", can_retry: status === "failed",
          }],
          has_more: false,
        });
      }
      if (url.startsWith("/v1/imports/rejected-connectors?")) return jsonResponse([]);
      if (url === "/v1/imports/call-1/history") {
        return jsonResponse({
          events: [{ status: "failed", failure_code: "source_unavailable", occurred_at: "2026-12-01T10:15:00Z" }],
          has_older: false,
        });
      }
      if (url === "/v1/imports/call-1/retry" && init?.method === "POST") {
        status = "queued";
        return jsonResponse({ id: "call-1", status }, 202);
      }
      return jsonResponse({}, 404);
    });

    render(<App />);
    expect(await screen.findByText("No connector deliveries have been rejected in the last 30 days.")).toBeVisible();
    const row = await screen.findByRole("article", { name: "Renewal recording" });
    expect(within(row).getByText(/the provider refused/i)).toBeVisible();
    await userEvent.click(within(row).getByRole("button", { name: "Retry import" }));
    expect(await screen.findByText("Retry queued · Renewal recording")).toBeVisible();
    expect(await within(row).findByText("queued")).toBeVisible();
    expect(fetchMock).toHaveBeenCalledWith("/v1/imports/call-1/retry", expect.objectContaining({ method: "POST" }));
    expect(within(row).getByRole("link", { name: "Renewal recording" })).toHaveAttribute("href", "#/calls/call-1");
  });

  it("validates scorecard totals and saves or restores the default weights", async () => {
    window.location.hash = "#/settings";
    const criteria = [
      { key: "talk_share", label: "Talk share", default_weight: 25 },
      { key: "monologue", label: "Monologue", default_weight: 20 },
      { key: "questions", label: "Questions", default_weight: 20 },
      { key: "interactivity", label: "Interactivity", default_weight: 15 },
      { key: "next_step", label: "Next step", default_weight: 20 },
    ];
    let active: Record<string, number> | null = null;
    const fetchMock = vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      const url = String(input);
      if (url === "/health") return jsonResponse({ status: "ok", version: "0.7.0" });
      if (url === "/auth/me") {
        return jsonResponse({ actor: "key:manager", org_id: "score-org", admin: true, semantic_search: false });
      }
      if (url === "/v1/settings") return jsonResponse({ competitors: [], trackers: [] });
      if (url === "/v1/settings/scorecard") {
        if (init?.method === "PUT") active = JSON.parse(String(init.body)).weights;
        return jsonResponse({
          criteria: criteria.map((item) => ({
            ...item, description: item.label + " guidance", weight: active?.[item.key] ?? item.default_weight,
          })),
        });
      }
      return jsonResponse({}, 404);
    });

    render(<App />);
    const card = await screen.findByRole("region", { name: "Call scorecard" });
    const talk = await within(card).findByRole("spinbutton", { name: "Talk share" });
    const next = within(card).getByRole("spinbutton", { name: "Next step" });
    const save = within(card).getByRole("button", { name: "Save weights" });
    await userEvent.clear(talk);
    await userEvent.type(talk, "0");
    expect(save).toBeDisabled();
    await userEvent.clear(next);
    await userEvent.type(next, "45");
    await userEvent.click(save);
    expect(await within(card).findByText("Scorecard saved.")).toBeVisible();
    expect(fetchMock).toHaveBeenCalledWith("/v1/settings/scorecard", expect.objectContaining({
      method: "PUT", body: JSON.stringify({ weights: {
        talk_share: 0, monologue: 20, questions: 20, interactivity: 15, next_step: 45,
      } }),
    }));

    await userEvent.click(within(card).getByRole("button", { name: "Use default weights" }));
    expect(talk).toHaveValue(25);
    await userEvent.click(save);
    expect(await within(card).findByText("Scorecard saved.")).toBeVisible();
    expect(fetchMock).toHaveBeenCalledWith("/v1/settings/scorecard", expect.objectContaining({
      method: "PUT", body: JSON.stringify({ weights: null }),
    }));
  });

  it("renders call detail, highlights evidence on click, and confirms delete via native dialog", async () => {
    window.location.hash = "#/calls/call-123";
    let deleted = false;

    vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url === "/health") return jsonResponse({ status: "ok", version: "0.7.0" });
      if (url === "/auth/me") {
        return jsonResponse({ actor: "key:dev", org_id: "org-1", admin: true, semantic_search: false });
      }
      if (url === "/v1/deals") return jsonResponse([]);
      if (url === "/v1/calls/call-123" && init?.method === "DELETE") {
        deleted = true;
        return new Response(null, { status: 204 });
      }
      if (url === "/v1/calls/call-123") {
        return jsonResponse({
          id: "call-123",
          call_id: "pricing-review",
          source: "text",
          status: "done",
          error: null,
          has_recording: false,
          recording_link: null,
          rep_speaker: "Alex",
          created_at: "2026-12-01T10:00:00Z",
          duration_s: 90,
          speakers: ["Alex", "Priya"],
          talk_share: { Alex: 0.45, Priya: 0.55 },
          summary: "Discussed pricing and rollout.",
          stats: {
            score: 82,
            rep: "Alex",
            longest_monologue_s: 20,
            questions: 4,
            switches_per_min: 3.2,
            rubric: [{ label: "Talk balance", points: 25, weight: 25 }],
          },
          insights: [
            {
              kind: "pricing_objection",
              title: "Pricing concern raised",
              detail: "Customer flagged budget constraint.",
              severity: "high",
              evidence: [{ segment_id: 1, start_s: 12, speaker: "Priya", quote: "It is expensive." }],
            },
          ],
          segments: [
            { id: 0, start_s: 0, speaker: "Alex", text: "Hi Priya, thanks for joining." },
            { id: 1, start_s: 12, speaker: "Priya", text: "It is expensive." },
          ],
          comments: [],
          trackers: [],
          deal: null,
        });
      }
      if (url.startsWith("/v1/calls?")) return jsonResponse([]);
      return jsonResponse({}, 404);
    });

    render(<App />);

    expect(await screen.findByRole("heading", { name: "pricing-review" })).toBeInTheDocument();
    expect(screen.getByText("Call score 82/100")).toBeInTheDocument();
    expect(screen.getByLabelText("Speaker timeline")).toBeInTheDocument();

    const transcriptSearch = screen.getByLabelText("Search within transcript");
    await userEvent.type(transcriptSearch, "expensive");
    expect(document.getElementById("seg-0")).toBeNull();
    expect(document.getElementById("seg-1")).toBeInTheDocument();
    await userEvent.clear(transcriptSearch);
    expect(document.getElementById("seg-0")).toBeInTheDocument();

    const evidenceBtn = screen.getByRole("button", { name: "Jump to 00:12, Priya" });
    await userEvent.click(evidenceBtn);
    await waitFor(() => {
      expect(document.getElementById("seg-1")).toHaveClass("hit");
    });

    await userEvent.click(screen.getByRole("button", { name: "Comments" }));
    expect(screen.getByLabelText("Add coaching note")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Highlights" }));
    expect(screen.getByRole("button", { name: "Jump to 00:12, Priya" })).toBeInTheDocument();

    await userEvent.click(screen.getByRole("button", { name: "Delete call" }));
    const dialog = screen.getByRole("dialog");
    expect(within(dialog).getByRole("heading", { name: "Delete call?" })).toBeInTheDocument();
    await userEvent.click(within(dialog).getByRole("button", { name: "Delete call" }));

    await waitFor(() => expect(deleted).toBe(true));
  });

  it("toggles Trends chart/table view and saves competitors in Settings", async () => {
    window.location.hash = "#/trends";
    let savedCompetitors: string[] = [];

    vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url === "/health") return jsonResponse({ status: "ok", version: "0.7.0" });
      if (url === "/auth/me") {
        return jsonResponse({ actor: "key:dev", org_id: "org-1", admin: false, semantic_search: false });
      }
      if (url.startsWith("/v1/trends")) {
        return jsonResponse({
          days: 30,
          totals: { calls: 4, avg_score: 79, calls_without_next_step: 1, calls_with_high: 2 },
          kinds: [{ kind: "pricing_objection", calls: 2 }],
          competitors: [{ name: "Gong", calls: 1 }],
          trackers: [],
          weekly: [{ week: "2026-11-23", calls: 4, calls_with_high: 2 }],
          needs_attention: [],
          reps: [],
        });
      }
      if (url === "/v1/settings" && init?.method === "PUT") {
        const body = JSON.parse(String(init.body));
        savedCompetitors = body.competitors;
        return jsonResponse({ competitors: savedCompetitors, trackers: [] });
      }
      if (url === "/v1/settings") {
        return jsonResponse({ competitors: ["Gong"], trackers: [] });
      }
      if (url === "/v1/settings/gemini") {
        return jsonResponse({
          configured: false,
          env_configured: false,
          model: "gemini-3-flash-preview",
          default_model: "gemini-3-flash-preview",
        });
      }
      if (url === "/v1/connectors") {
        return jsonResponse({
          zoom: { configured: false, webhook_url: "http://localhost:8000/v1/orgs/1/connectors/zoom/webhook" },
          google_meet: { configured: false, redirect_uri: "http://localhost:8000/v1/connectors/google/callback", connections: [] },
          hubspot: { configured: false },
        });
      }
      if (url === "/v1/access") {
        return jsonResponse({ keys: [], domains: [], admins: [], sign_ins: [] });
      }
      return jsonResponse({}, 404);
    });

    render(<App />);

    expect(await screen.findByRole("heading", { name: "Coaching & call trends" })).toBeInTheDocument();
    const toggleButtons = screen.getAllByRole("button", { name: "Show as table" });
    await userEvent.click(toggleButtons[0]);
    expect(screen.getByRole("button", { name: "Show as chart" })).toBeInTheDocument();

    await userEvent.click(screen.getByRole("link", { name: "Settings" }));
    const compBox = await screen.findByLabelText("Competitor names");
    await userEvent.clear(compBox);
    await userEvent.type(compBox, "Gong\nChorus");
    const competitorForm = compBox.closest("form");
    expect(competitorForm).not.toBeNull();
    await userEvent.click(within(competitorForm!).getByRole("button", { name: "Save" }));

    expect(await screen.findByText(/Saved 2 competitor name\(s\)/)).toBeInTheDocument();
    expect(savedCompetitors).toEqual(["Gong", "Chorus"]);
  });

  it("submits pasted transcript from AddCallPanel and navigates to the new call", async () => {
    let analyzedPayload: { call_id: string; transcript: string } | null = null;

    vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url === "/health") return jsonResponse({ status: "ok", version: "0.7.0" });
      if (url === "/auth/me") {
        return jsonResponse({ actor: "key:dev", org_id: "org-1", admin: false, semantic_search: false });
      }
      if (url === "/v1/analyze" && init?.method === "POST") {
        analyzedPayload = JSON.parse(String(init.body));
        return jsonResponse({ id: "new-call-1" });
      }
      if (url === "/v1/calls/new-call-1") {
        return jsonResponse({
          id: "new-call-1",
          call_id: "demo-call",
          source: "text",
          status: "done",
          error: null,
          has_recording: false,
          recording_link: null,
          rep_speaker: "Alex",
          created_at: "2026-12-01T10:00:00Z",
          duration_s: 30,
          speakers: ["Alex", "Priya"],
          talk_share: { Alex: 0.5, Priya: 0.5 },
          summary: "Quick intro.",
          stats: null,
          insights: [],
          segments: [{ id: 0, start_s: 0, speaker: "Alex", text: "Hello!" }],
          comments: [],
          trackers: [],
          deal: null,
        });
      }
      if (url === "/v1/deals") return jsonResponse([]);
      if (url.startsWith("/v1/calls?")) return jsonResponse([]);
      return jsonResponse({}, 404);
    });

    render(<App />);

    await userEvent.click(await screen.findByRole("button", { name: "Paste a transcript" }));

    const pastePanel = screen.getByRole("tabpanel", { name: "Paste a transcript" });
    await userEvent.type(within(pastePanel).getByLabelText("Call name (optional)"), "demo-call");
    await userEvent.type(
      within(pastePanel).getByLabelText("Transcript: one turn per line, [mm:ss] Speaker: text"),
      "[[00:00] Alex: Hello!",
    );
    await userEvent.click(within(pastePanel).getByRole("button", { name: "Analyze transcript" }));

    expect(await screen.findByRole("heading", { name: "demo-call" })).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Your first call is ready" })).toBeVisible();
    expect(screen.getByRole("link", { name: "Open Review Inbox" })).toHaveAttribute("href", "#/reviews");
    expect(analyzedPayload).toEqual({ call_id: "demo-call", transcript: "[00:00] Alex: Hello!" });
  });

  it("lets a new workspace review a fictional sample without saving it", async () => {
    const fetchMock = vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const url = String(input);
      if (url === "/health") return jsonResponse({ status: "ok" });
      if (url === "/auth/me") return jsonResponse({ actor: "user:pilot", org_id: "org-sample", admin: false });
      if (url.startsWith("/v1/calls?")) return jsonResponse([]);
      return jsonResponse({}, 404);
    });
    render(<App />);

    await userEvent.click(await screen.findByRole("button", { name: "Try a sample review" }));
    const heading = screen.getByRole("heading", { name: "Sample review: a budget objection" });
    expect(heading).toHaveFocus();
    expect(screen.getByText(/Nothing is saved to your workspace/)).toBeVisible();
    await userEvent.click(screen.getByRole("button", { name: /00:50 Next step not agreed/ }));
    expect(screen.getByText(/Not yet. I need to see the breakdown first/)).toBeVisible();
    await userEvent.click(screen.getByRole("button", { name: "Close sample" }));
    expect(screen.getByRole("button", { name: "Try a sample review" })).toHaveFocus();
    expect(fetchMock.mock.calls.every(([, options]) => !options?.method || options.method === "GET")).toBe(true);
  });

  it("keeps a failed upload selected for retry, then opens the accepted call’s status", async () => {
    let attempts = 0;
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      const url = String(input);
      if (url === "/health") return jsonResponse({ status: "ok" });
      if (url === "/auth/me") return jsonResponse({ actor: "user:pilot", org_id: "org-upload", admin: false });
      if (url.startsWith("/v1/calls?")) return jsonResponse([]);
      if (url === "/v1/calls/upload" && init?.method === "POST") {
        attempts += 1;
        expect((init.body as FormData).get("file")).toBeInstanceOf(File);
        expect((init.body as FormData).get("recording_language")).toBe("en");
        return attempts === 1 ? jsonResponse({ detail: "Could not upload recording" }, 503)
          : jsonResponse({ id: "q1", status: "queued" }, 202);
      }
      if (url === "/v1/calls/q1") return jsonResponse({ id: "q1", call_id: "First recording", status: "queued",
        source: "audio", created_at: "2026-12-21T09:00:00Z", segments: [], insights: [], trackers: [], comments: [] });
      return jsonResponse({}, 404);
    });
    render(<App />);
    await userEvent.click(await screen.findByRole("button", { name: "Upload a recording" }));
    const picker = screen.getByLabelText(/Recording \(wav/);
    await userEvent.upload(picker, new File(["WAV fixture"], "sample.wav", { type: "audio/wav" }));
    await userEvent.click(screen.getByRole("button", { name: "Upload and analyze" }));
    expect(attempts).toBe(0);
    expect(await screen.findByText(/Confirm the recording is English-only/)).toBeVisible();
    await userEvent.click(screen.getByRole("checkbox", { name: /This recording contains English speech only/ }));
    await userEvent.click(screen.getByRole("button", { name: "Upload and analyze" }));
    expect(await screen.findByRole("alert")).toBeVisible();
    await userEvent.click(screen.getByRole("button", { name: "Upload and analyze" }));
    expect(await screen.findByRole("heading", { name: "Recording queued" })).toBeVisible();
    expect(attempts).toBe(2);
  });

  it("explains a failed Zoom source without retrying the expired download", async () => {
    window.location.hash = "#/imports?status=failed";
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const url = String(input);
      if (url === "/auth/me") return jsonResponse({ actor: "user:reviewer", org_id: "org-zoom", admin: true });
      if (url === "/health") return jsonResponse({ status: "ok" });
      if (url.startsWith("/v1/imports/rejected-connectors?")) return jsonResponse([]);
      if (url.startsWith("/v1/imports?")) return jsonResponse({
        imports: [{ id: "z1", external_id: "Discovery meeting", source: "zoom", status: "failed",
          created_at: "2026-12-01T10:00:00Z", failure_code: "source_unavailable", can_retry: false,
          needs_fresh_source: true, can_resume_from_zoom: true }],
        has_more: false,
      });
      return jsonResponse({}, 404);
    });
    render(<App />);
    const item = await screen.findByRole("article", { name: "Discovery meeting" });
    expect(within(item).getByRole("heading", { name: "Zoom needs a fresh source" })).toBeVisible();
    expect(within(item).getByText(/newer Zoom delivery/)).toBeVisible();
    expect(within(item).queryByRole("button", { name: "Retry import" })).not.toBeInTheDocument();
    expect(within(item).getByRole("link", { name: "Add a fresh copy" })).toHaveAttribute("href", "#/?add=1");
  });

  it("shows an assigned coaching action and lets the rep acknowledge without completing it", async () => {
    window.location.hash = "#/reviews";
    const action = { id: "coach-1", call_id: "call-1", call_name: "Pilot call", segment_idx: 0,
      evidence_start_s: 18, evidence_speaker: "Sam", evidence_text: "Above budget", evidence_available: true,
      instruction: "Ask who approves the budget.", assignee: "rep@example.com", due_on: "2030-01-03",
      status: "assigned", can_acknowledge: true, can_complete: false };
    const request = vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      const url = String(input);
      if (url === "/auth/me") return jsonResponse({ actor: "user:rep@example.com", org_id: "org-1", admin: false });
      if (url === "/health") return jsonResponse({ status: "ok" });
      if (url.startsWith("/v1/reviews?")) return jsonResponse({ calls: [], assignees: [], has_more: false });
      if (url.startsWith("/v1/coaching-actions?")) {
        const params = new URLSearchParams(url.split("?")[1]);
        return jsonResponse({ actions: params.get("queue") === "completed" ? [] : [action], assignees: [], has_more: false });
      }
      if (url === "/v1/coaching-actions/coach-1" && init?.method === "PATCH") {
        expect(JSON.parse(String(init.body))).toEqual({ action: "acknowledge" });
        return jsonResponse({ ...action, status: "acknowledged", can_acknowledge: false });
      }
      return jsonResponse({}, 404);
    });
    render(<App />);
    const actions = await screen.findByRole("region", { name: "Coaching actions" });
    expect(await within(actions).findByText(action.instruction)).toBeVisible();
    expect(within(actions).getByRole("link", { name: /Pilot call.*0:18/ })).toHaveAttribute("href", "#/calls/call-1?line=0");
    expect(within(actions).queryByRole("button", { name: "Mark complete" })).not.toBeInTheDocument();
    await userEvent.click(within(actions).getByRole("button", { name: "Acknowledge" }));
    expect(await within(actions).findByText("Acknowledged")).toBeVisible();
    expect(request.mock.calls.filter(([, init]) => init?.method === "PATCH")).toHaveLength(1);
    await userEvent.selectOptions(within(actions).getByLabelText("Show actions"), "completed");
    expect(await within(actions).findByText("No coaching actions match this filter.")).toBeVisible();
  });

  it("creates a purpose-scoped API key with an expiry and reveals it once", async () => {
    window.location.hash = "#/settings";
    let createdPayload: unknown = null;
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      const url = String(input);
      if (url === "/health") return jsonResponse({ status: "ok", version: "0.7.0" });
      if (url === "/auth/me") {
        return jsonResponse({ actor: "key:admin", org_id: "org-1", admin: true, semantic_search: false });
      }
      if (url === "/v1/settings") return jsonResponse({ competitors: [], trackers: [] });
      if (url === "/v1/settings/gemini") return jsonResponse({ configured: false, env_configured: false, model: "", default_model: "" });
      if (url === "/v1/settings/scorecard") return jsonResponse({ criteria: [] });
      if (url === "/v1/connectors") return jsonResponse({ zoom: { configured: false, webhook_url: "" }, google_meet: { configured: false, redirect_uri: "", connections: [] }, hubspot: { configured: false } });
      if (url === "/v1/access") return jsonResponse({ keys: [], domains: [], admins: [], sign_ins: [] });
      if (url === "/v1/keys" && init?.method === "POST") {
        createdPayload = JSON.parse(String(init.body));
        return jsonResponse({ key: "cs_secret_once", expires_at: "2027-03-07T00:00:00Z" }, 201);
      }
      return jsonResponse({}, 404);
    });

    render(<App />);
    await screen.findByRole("heading", { name: "Access" });
    await userEvent.type(await screen.findByLabelText("Key name"), "Nightly import");
    await userEvent.selectOptions(await screen.findByLabelText("Purpose"), "import");
    await userEvent.selectOptions(await screen.findByLabelText("Expires in"), "90");
    await userEvent.click(screen.getByRole("button", { name: "Create key" }));

    expect(createdPayload).toEqual({ name: "Nightly import", purpose: "import", expires_in_days: 90 });
    expect(await screen.findByLabelText("API key")).toHaveValue("cs_secret_once");
    await userEvent.click(screen.getByRole("button", { name: "Done" }));
    expect(screen.queryByLabelText("API key")).not.toBeInTheDocument();
  });

  it("allows admins to save and remove an encrypted Gemini API key in Settings", async () => {
    window.location.hash = "#/settings";
    let geminiState = {
      configured: false,
      env_configured: false,
      model: "gemini-3-flash-preview",
      default_model: "gemini-3-flash-preview",
    };

    vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url === "/health") return jsonResponse({ status: "ok", version: "0.7.0" });
      if (url === "/auth/me") {
        return jsonResponse({
          actor: "key:admin",
          org_id: "org-1",
          admin: true,
          semantic_search: geminiState.configured,
        });
      }
      if (url.startsWith("/v1/calls")) return jsonResponse([]);
      if (url === "/v1/settings") return jsonResponse({ competitors: [], trackers: [] });
      if (url === "/v1/settings/gemini" && init?.method === "PUT") {
        const body = JSON.parse(String(init.body));
        geminiState = {
          configured: body.api_key === "" ? false : Boolean(body.api_key || geminiState.configured),
          env_configured: false,
          model: body.model || geminiState.default_model,
          default_model: "gemini-3-flash-preview",
        };
        return jsonResponse(geminiState);
      }
      if (url === "/v1/settings/gemini") return jsonResponse(geminiState);
      if (url === "/v1/connectors") {
        return jsonResponse({
          zoom: { configured: false, webhook_url: "http://localhost:8000/v1/orgs/1/connectors/zoom/webhook" },
          google_meet: { configured: false, redirect_uri: "http://localhost:8000/v1/connectors/google/callback", connections: [] },
          hubspot: { configured: false },
        });
      }
      if (url === "/v1/access") return jsonResponse({ keys: [], domains: [], admins: [], sign_ins: [] });
      return jsonResponse({}, 404);
    });

    render(<App />);

    const geminiSection = await screen.findByRole("region", { name: "Gemini LLM" });
    const keyInput = await within(geminiSection).findByLabelText("Gemini API key");
    await userEvent.type(keyInput, "AIza_test_key");
    await userEvent.click(within(geminiSection).getByRole("button", { name: "Save" }));

    expect(
      await within(geminiSection).findByText(/Gemini key saved \(gemini-3-flash-preview\)/),
    ).toBeInTheDocument();

    // Saving Gemini key updates semantic_search so the Meaning toggle appears on Calls
    await userEvent.click(screen.getByRole("link", { name: "Calls" }));
    expect(await screen.findByRole("button", { name: "Meaning" })).toBeInTheDocument();

    await userEvent.click(screen.getByRole("link", { name: "Settings" }));
    const geminiAfterReturn = await screen.findByRole("region", { name: "Gemini LLM" });
    await userEvent.click(await within(geminiAfterReturn).findByRole("button", { name: "Remove key" }));
    const dialog = screen.getByRole("dialog");
    await userEvent.click(within(dialog).getByRole("button", { name: "Remove key" }));

    expect(await within(geminiAfterReturn).findByText("Gemini API key removed.")).toBeInTheDocument();
  });
});
