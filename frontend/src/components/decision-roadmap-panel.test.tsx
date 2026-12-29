import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import messages from "../../messages/en.json";
import type { DecisionDossier } from "@/lib/evidence-api";
import { renderWithProviders, requestBody, stubApi } from "@/test/auth-helpers";
import { DecisionRoadmapPanel } from "./decision-roadmap-panel";

const D = messages.Decision;
const BASE = "/api/ventures/v1";
const RATIONALE = "Eight landlord interviews confirmed the problem and the concierge pilot passed its bar.";

function dossier(proceed: { available: boolean; reasons: string[] }): DecisionDossier {
  const open = { available: true, reasons: [] };
  return {
    generated_at: "2026-12-29T00:00:00Z",
    stages: [
      { slug: "idea_discovery", status: "completed" },
      { slug: "decision_roadmap", status: "not_started" },
    ],
    dfv: { scores: { desirability: 30, feasibility: 20, viability: 40, overall: 30 }, verdict: "rethink", kind: "rubric_score" },
    experiments: { total: 8, counts: { passed: 0, failed: 0, inconclusive: 0, not_run: 8 }, decision_signal: "not_started", critical: [] },
    finance: { metrics: { currency: "USD", seed_required: 721074 }, unit_economics: null, warnings: ["operating_loss_remains"] },
    evidence: { total: 2, qualifying: 0, by_origin_group: { synthetic: 2 }, by_review_state: { unreviewed: 2 } },
    hypotheses: { total: 0, by_state: {}, backlog: [] },
    contradictions: [],
    choices: { proceed_pilot: proceed, validate_further: open, pivot: open, hold: open, stop: open },
    warnings: ["operating_loss_remains"],
  };
}

const BLOCKED = dossier({ available: false, reasons: ["critical_experiments_not_passed", "no_qualifying_real_evidence"] });

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("DecisionRoadmapPanel", () => {
  it("summarizes the dossier and disables proceed with the reasons", async () => {
    stubApi({ [`${BASE}/decision-dossier`]: { body: BLOCKED }, [`${BASE}/evidence`]: { body: [] } });
    renderWithProviders(<DecisionRoadmapPanel ventureId="v1" savedAnswers={null} status="not_started" />);

    expect(await screen.findByTestId("dossier-experiments")).toHaveTextContent("0 of 8");
    expect(screen.getByTestId("dossier-experiments")).toHaveTextContent("8 not run");
    expect(screen.getByTestId("dossier-dfv")).toHaveTextContent(D.dossier.rubricNote);
    expect(screen.getByTestId("dossier-seed")).toHaveTextContent("$721,074");
    expect(screen.getByTestId("dossier")).toHaveTextContent(D.warnings.operating_loss_remains);

    const choices = screen.getByTestId("decision-choices");
    expect(within(choices).getByRole("radio", { name: D.choices.proceed_pilot })).toBeDisabled();
    expect(within(choices).getByRole("radio", { name: D.choices.hold })).toBeEnabled();
    expect(screen.getByTestId("unavailable-proceed_pilot")).toHaveTextContent(D.reasons.no_qualifying_real_evidence);
  });

  it("submits the founder's decision with a roadmap", async () => {
    const fetchMock = stubApi({
      [`${BASE}/decision-dossier`]: { body: BLOCKED },
      [`${BASE}/evidence`]: { body: [] },
      [`${BASE}/stages/decision_roadmap`]: { body: { status: "completed", answers: {} } },
    });
    renderWithProviders(<DecisionRoadmapPanel ventureId="v1" savedAnswers={null} status="not_started" />);

    fireEvent.click(await screen.findByRole("radio", { name: D.choices.validate_further }));
    fireEvent.change(screen.getByLabelText(D.rationale), { target: { value: RATIONALE } });
    fireEvent.click(screen.getByRole("button", { name: D.roadmap.add }));
    fireEvent.change(screen.getByLabelText(D.roadmap.task), { target: { value: "Interview 10 more landlords" } });
    fireEvent.click(screen.getByRole("button", { name: D.submit }));

    await waitFor(() =>
      expect(requestBody(fetchMock, `${BASE}/stages/decision_roadmap`)).toMatchObject({
        complete: true,
        answers: {
          choice: "validate_further",
          rationale: RATIONALE,
          roadmap_items: [expect.objectContaining({ task: "Interview 10 more landlords" })],
        },
      }),
    );
  });

  it("shows the server's reasons when a submission is refused", async () => {
    stubApi({
      [`${BASE}/decision-dossier`]: { body: BLOCKED },
      [`${BASE}/evidence`]: { body: [] },
      [`${BASE}/stages/decision_roadmap`]: {
        status: 422,
        body: { detail: { detail: "decision_incomplete", problems: ["choice_required", "rationale_too_short"] } },
      },
    });
    renderWithProviders(<DecisionRoadmapPanel ventureId="v1" savedAnswers={null} status="not_started" />);

    fireEvent.click(await screen.findByRole("button", { name: D.submit }));
    const error = await screen.findByTestId("decision-error");
    expect(error).toHaveTextContent(D.reasons.choice_required);
    expect(error).toHaveTextContent(D.reasons.rationale_too_short);
  });

  it("shows when the decision was submitted and its frozen reference", async () => {
    stubApi({ [`${BASE}/decision-dossier`]: { body: BLOCKED }, [`${BASE}/evidence`]: { body: [] } });
    renderWithProviders(
      <DecisionRoadmapPanel
        ventureId="v1"
        status="completed"
        savedAnswers={{
          choice: "hold",
          rationale: RATIONALE,
          decided_at: "2026-12-29T09:00:00Z",
          dossier_hash: "abcdef1234567890",
        }}
      />,
    );
    expect(screen.getByTestId("decision-submitted")).toHaveTextContent("abcdef123456");
    expect(await screen.findByRole("radio", { name: D.choices.hold })).toBeChecked();
  });

  it("shows gate badges, blocking risks and gate reasons for proceed", async () => {
    const withGates = {
      ...dossier({ available: false, reasons: ["critical_risk_unresolved", "gate_not_passed:G3"] }),
      gates: {
        policy_version: "2027.1",
        faculty_review: "not_configured" as const,
        gates: [{ id: "G3" as const, key: "mvp_safety", stages: ["mvp"], state: "blocked" as const, failed: ["critical_risk_unresolved"] }],
      },
      risks: { total: 1, blocking: [{ id: "k1", title: "Unvetted contractors", lens: "people", residual_severity: "critical", status: "open" }] },
    };
    stubApi({ [`${BASE}/decision-dossier`]: { body: withGates }, [`${BASE}/evidence`]: { body: [] } });
    renderWithProviders(<DecisionRoadmapPanel ventureId="v1" savedAnswers={null} status="not_started" />);

    expect(await screen.findByTestId("gate-G3")).toHaveTextContent("G3");
    expect(screen.getByTestId("dossier-risks")).toHaveTextContent("Unvetted contractors");
    const reasons = screen.getByTestId("unavailable-proceed_pilot");
    expect(reasons).toHaveTextContent(D.reasons.critical_risk_unresolved);
    expect(reasons).toHaveTextContent("G3 hasn't passed yet.");
  });
});

