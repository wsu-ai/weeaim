import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import messages from "../../messages/en.json";
import type { GatesResult, Respondent, Risk } from "@/lib/evidence-api";
import { renderWithProviders, stubApi } from "@/test/auth-helpers";
import { GatesStrip, RespondentsSection, RiskRegister } from "./validation-panels";

const G = messages.Gates;
const R = messages.Respondents;
const K = messages.Risks;
const BASE = "/api/ventures/v1";

const GATES: GatesResult = {
  policy_version: "2027.1",
  faculty_review: "not_configured",
  gates: [
    { id: "G1", key: "problem_segment", stages: [], state: "passed", failed: [] },
    { id: "G2", key: "demand", stages: [], state: "not_ready", failed: ["no_real_demand_evidence"] },
    { id: "G3", key: "mvp_safety", stages: [], state: "blocked", failed: ["critical_risk_unresolved"] },
    { id: "G4", key: "model_experiments", stages: [], state: "not_ready", failed: ["no_experiments"] },
    { id: "G5", key: "financial_market", stages: [], state: "not_ready", failed: ["no_projection"] },
    { id: "G6", key: "decision", stages: [], state: "not_ready", failed: ["gate_not_passed:G2"] },
  ],
};

const RESPONDENT: Respondent = {
  id: "r1",
  code: "R-001",
  segment: "Small landlords",
  recruitment_channel: "",
  eligibility: "eligible",
  eligibility_note: "",
  consents: [
    {
      id: "c1",
      respondent_id: "r1",
      purpose: "Discovery interview",
      scope: "",
      instrument_version: "v1",
      captured_at: "2026-12-20T00:00:00Z",
      withdrawn_at: null,
      withdrawal_note: null,
      active: true,
    },
  ],
  has_active_consent: true,
  created_at: "2026-12-20T00:00:00Z",
};

const RISK: Risk = {
  id: "k1",
  title: "Unvetted contractors in tenants' homes",
  description: "",
  stakeholder: "Tenants",
  lens: "people",
  category: "safety",
  severity: "critical",
  residual_severity: "critical",
  mitigation: "",
  owner: "Jane",
  status: "open",
  blocking: true,
  row_version: 1,
  created_at: "2026-12-20T00:00:00Z",
  updated_at: "2026-12-20T00:00:00Z",
};

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("GatesStrip", () => {
  it("shows each gate's state and what it still needs, in words", async () => {
    stubApi({ [`${BASE}/gates`]: { body: GATES } });
    renderWithProviders(<GatesStrip ventureId="v1" />);

    expect(await screen.findByTestId("gate-G1")).toHaveTextContent(`G1 · ${G.states.passed}`);
    expect(screen.getByTestId("gate-G3")).toHaveTextContent(G.states.blocked);
    const strip = screen.getByTestId("gates-strip");
    expect(strip).toHaveTextContent(G.reasons.no_real_demand_evidence);
    expect(strip).toHaveTextContent(G.reasons.critical_risk_unresolved);
    expect(strip).toHaveTextContent("G2 hasn't passed yet.");
    expect(strip).toHaveTextContent(G.facultyNotConfigured);
  });
});

describe("RespondentsSection", () => {
  it("warns against personal data and adds a respondent by code", async () => {
    const fetchMock = stubApi({
      [`${BASE}/respondents`]: (init) => (init.method === "POST" ? { status: 201, body: RESPONDENT } : { body: [] }),
    });
    renderWithProviders(<RespondentsSection ventureId="v1" />);

    expect(screen.getByRole("note")).toHaveTextContent(R.privacy);
    fireEvent.change(screen.getByLabelText(R.segment), { target: { value: "Small landlords" } });
    fireEvent.click(screen.getByRole("button", { name: R.add }));
    await waitFor(() => expect(fetchMock.mock.calls.some(([, i]) => (i as RequestInit)?.method === "POST")).toBe(true));
    const post = fetchMock.mock.calls.find(([, i]) => (i as RequestInit)?.method === "POST")!;
    expect(JSON.parse((post[1] as RequestInit).body as string)).toEqual({ segment: "Small landlords", eligibility: "eligible" });
  });

  it("asks for confirmation before withdrawing consent", async () => {
    const fetchMock = stubApi({
      [`${BASE}/respondents`]: { body: [RESPONDENT] },
      [`${BASE}/respondents/r1/consents/c1/withdraw`]: { body: { ...RESPONDENT.consents[0], active: false } },
    });
    renderWithProviders(<RespondentsSection ventureId="v1" />);

    const item = await screen.findByTestId("respondent-item");
    expect(item).toHaveTextContent("R-001");
    fireEvent.click(within(item).getByRole("button", { name: R.withdraw }));
    const dialog = within(item).getByRole("alertdialog", { name: R.confirmWithdrawTitle });
    expect(dialog).toHaveTextContent(R.confirmWithdraw);
    expect(fetchMock.mock.calls.some(([url]) => String(url).endsWith("/withdraw"))).toBe(false);
    fireEvent.click(within(dialog).getByRole("button", { name: R.confirmWithdrawYes }));
    await waitFor(() => expect(fetchMock.mock.calls.some(([url]) => String(url).endsWith("/withdraw"))).toBe(true));
  });
});

describe("RiskRegister", () => {
  it("highlights a blocking risk and requires mitigation text before mitigating", async () => {
    stubApi({ [`${BASE}/risks`]: { body: [RISK] } });
    renderWithProviders(<RiskRegister ventureId="v1" />);

    const item = await screen.findByTestId("risk-item");
    expect(within(item).getByTestId("risk-blocking")).toHaveTextContent(K.blocking);

    // The new-risk form: choosing "Mitigated" without mitigation text is refused.
    const form = screen.getAllByLabelText(K.fields.status)[0];
    fireEvent.change(screen.getAllByLabelText(K.fields.title)[0], { target: { value: "Data leak" } });
    fireEvent.change(form, { target: { value: "mitigated" } });
    expect(screen.getByText(K.mitigationRequired)).toBeInTheDocument();
    expect(screen.getAllByRole("button", { name: K.add })[0]).toBeDisabled();
  });
});
