import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import messages from "../../messages/en.json";
import type { Evidence, Hypothesis } from "@/lib/evidence-api";
import { renderWithProviders, requestBody, stubApi } from "@/test/auth-helpers";
import { EvidenceWorkspace } from "./evidence-workspace";

const E = messages.Evidence;
const BASE = "/api/ventures/v1";

const INTERVIEW: Evidence = {
  id: "e1",
  origin: "direct_interview",
  origin_group: "real",
  review_state: "reviewed",
  qualifies: true,
  statement: "Landlord spends 3 hours a week chasing contractors.",
  source_title: null,
  source_url: null,
  publisher: null,
  excerpt: null,
  published_at: null,
  accessed_at: null,
  observed_at: "2026-12-10",
  geography: null,
  method: "Interview",
  sample_size: 1,
  persona_id: null,
  respondent_id: "r1",
  consent_id: "c1",
  derived_from_id: null,
  review_note: null,
  reviewed_at: "2026-12-11T00:00:00Z",
  row_version: 2,
  created_at: "2026-12-10T00:00:00Z",
  updated_at: "2026-12-11T00:00:00Z",
};
const PERSONA_CHAT: Evidence = {
  ...INTERVIEW,
  id: "e2",
  origin: "synthetic_dialogue",
  origin_group: "synthetic",
  review_state: "unreviewed",
  qualifies: false,
  statement: "Persona: I'd pay for that.",
  persona_id: "p1",
};

const HYPOTHESIS: Hypothesis = {
  id: "h1",
  key: "H-001",
  stage_slug: null,
  state: "testing",
  current: {
    id: "hv1",
    version_no: 1,
    claim: "Small landlords lose 2+ hours a week on repairs.",
    segment: "",
    metric: "Hours/week",
    threshold: ">= 2",
    falsification_condition: "< 1",
    rationale: "",
    materiality: "high",
    impact: 5,
    uncertainty: 4,
    risk_score: 20,
    revision_reason: null,
    created_at: "2026-12-10T00:00:00Z",
  },
  registration_gaps: [],
  allowed_transitions: ["inconclusive"],
  qualifying_supports: 0,
  qualifying_contradicts: 0,
  evidence: [{ link_id: "l1", version_no: 1, polarity: "contradicts", rationale: "", evidence: PERSONA_CHAT }],
  created_at: "2026-12-10T00:00:00Z",
  updated_at: "2026-12-10T00:00:00Z",
};

afterEach(() => {
  vi.unstubAllGlobals();
});

function stub(extra = {}) {
  return stubApi({
    [`${BASE}/evidence`]: { body: [INTERVIEW, PERSONA_CHAT] },
    [`${BASE}/hypotheses/backlog`]: { body: { basis: "impact x uncertainty", items: [HYPOTHESIS] } },
    ...extra,
  });
}

describe("EvidenceWorkspace", () => {
  it("labels every record by origin and says whether it counts as validation", async () => {
    stub();
    renderWithProviders(<EvidenceWorkspace ventureId="v1" defaultOpen />);

    const items = await screen.findAllByTestId("evidence-item");
    expect(items).toHaveLength(2);
    expect(within(items[0]).getByTestId("origin-badge")).toHaveTextContent(`${E.groups.real} · ${E.origins.direct_interview}`);
    expect(items[0]).toHaveTextContent(E.qualifies);
    expect(within(items[1]).getByTestId("origin-badge")).toHaveTextContent(
      `${E.groups.synthetic} · ${E.origins.synthetic_dialogue}`,
    );
    expect(items[1]).toHaveTextContent(E.doesNotQualify);
  });

  it("only offers human-gathered origins when adding evidence", async () => {
    const fetchMock = stub({ [`${BASE}/evidence`]: (init: RequestInit) => (init.method === "POST" ? { status: 201, body: INTERVIEW } : { body: [] }) });
    renderWithProviders(<EvidenceWorkspace ventureId="v1" defaultOpen />);

    const select = screen.getByLabelText(E.originLabel);
    const options = within(select).getAllByRole("option").map((o) => (o as HTMLOptionElement).value);
    expect(options).not.toContain("synthetic_dialogue");
    expect(options).not.toContain("ai_assumption");

    fireEvent.change(select, { target: { value: "survey" } });
    fireEvent.change(screen.getByLabelText(E.statement), { target: { value: "7 of 10 respondents chase repairs weekly." } });
    fireEvent.change(screen.getByLabelText(E.sampleSize), { target: { value: "10" } });
    fireEvent.click(screen.getByRole("button", { name: E.addEvidence }));

    const isPost = ([, init]: unknown[]) => (init as RequestInit | undefined)?.method === "POST";
    await waitFor(() => expect(fetchMock.mock.calls.some(isPost)).toBe(true));
    const post = fetchMock.mock.calls.find(isPost)!;
    expect(JSON.parse((post[1] as RequestInit).body as string)).toMatchObject({
      origin: "survey",
      statement: "7 of 10 respondents chase repairs weekly.",
      sample_size: 10,
    });
  });

  it("shows contradicting evidence and the server's reason for refusing a transition", async () => {
    stub({
      [`${BASE}/hypotheses/h1/transition`]: {
        status: 409,
        body: { detail: { detail: "transition_refused", problems: ["no_qualifying_supporting_evidence"] } },
      },
    });
    renderWithProviders(<EvidenceWorkspace ventureId="v1" defaultOpen />);

    const item = await screen.findByTestId("hypothesis-item");
    expect(item).toHaveTextContent("H-001");
    expect(item).toHaveTextContent(E.riskScore.replace("{score}", "20"));
    expect(item).toHaveTextContent(`${E.polarity.contradicts}:`);
    fireEvent.click(within(item).getByRole("button", { name: E.moveTo.supported }));

    expect(await screen.findByTestId("transition-refused")).toHaveTextContent(E.reasons.no_qualifying_supporting_evidence);
  });

  it("revises a hypothesis with a reason, keeping the earlier version", async () => {
    const fetchMock = stub({ [`${BASE}/hypotheses/h1/versions`]: { status: 201, body: HYPOTHESIS } });
    renderWithProviders(<EvidenceWorkspace ventureId="v1" defaultOpen />);

    const item = await screen.findByTestId("hypothesis-item");
    fireEvent.click(within(item).getByRole("button", { name: E.revise }));
    const save = within(item).getByRole("button", { name: E.saveRevision });
    expect(save).toBeDisabled(); // a reason is required
    fireEvent.change(within(item).getByLabelText(E.revisionReason), { target: { value: "Interviews say 3 hours" } });
    fireEvent.click(save);

    await waitFor(() => expect(requestBody(fetchMock, `${BASE}/hypotheses/h1/versions`)).toMatchObject({
      claim: HYPOTHESIS.current.claim,
      revision_reason: "Interviews say 3 hours",
    }));
  });

  it("explains why an interview can't be reviewed yet", async () => {
    const pending = { ...INTERVIEW, id: "e9", review_state: "unreviewed" as const, qualifies: false, respondent_id: null, consent_id: null };
    stub({
      [`${BASE}/evidence`]: { body: [pending] },
      [`${BASE}/evidence/e9/review`]: {
        status: 409,
        body: { detail: { detail: "review_refused", problems: ["interview_needs_respondent"] } },
      },
      [`${BASE}/gates`]: { body: { policy_version: "2027.1", faculty_review: "not_configured", gates: [] } },
      [`${BASE}/respondents`]: { body: [] },
      [`${BASE}/risks`]: { body: [] },
    });
    renderWithProviders(<EvidenceWorkspace ventureId="v1" defaultOpen />);

    const item = await screen.findByTestId("evidence-item");
    fireEvent.click(within(item).getByRole("button", { name: E.markReviewed }));
    expect(await screen.findByTestId("review-refused")).toHaveTextContent(E.reasons.interview_needs_respondent);
  });

  it("offers respondent and consent pickers for interviews only", async () => {
    stub({
      [`${BASE}/gates`]: { body: { policy_version: "2027.1", faculty_review: "not_configured", gates: [] } },
      [`${BASE}/respondents`]: {
        body: [{ id: "r1", code: "R-001", segment: "", recruitment_channel: "", eligibility: "eligible", eligibility_note: "",
                 consents: [{ id: "c1", respondent_id: "r1", purpose: "Discovery", scope: "", instrument_version: "",
                              captured_at: "2026-12-20T00:00:00Z", withdrawn_at: null, withdrawal_note: null, active: true }],
                 has_active_consent: true, created_at: "2026-12-20T00:00:00Z" }],
      },
      [`${BASE}/risks`]: { body: [] },
    });
    renderWithProviders(<EvidenceWorkspace ventureId="v1" defaultOpen />);

    const box = await screen.findByTestId("interview-respondent");
    expect(box).toHaveTextContent(E.interviewRule);
    await within(box).findByRole("option", { name: "R-001" });
    fireEvent.change(within(box).getByLabelText(E.respondent), { target: { value: "r1" } });
    expect((within(box).getByLabelText(E.consent) as HTMLSelectElement).value).toBe("c1"); // active consent preselected
    fireEvent.change(screen.getByLabelText(E.originLabel), { target: { value: "survey" } });
    expect(screen.queryByTestId("interview-respondent")).not.toBeInTheDocument();
  });
});
