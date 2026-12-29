import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import messages from "../../messages/en.json";
import type { DfvRubricResult, RegisteredExperiment } from "@/lib/evidence-api";
import { renderWithProviders, requestBody, stubApi } from "@/test/auth-helpers";
import { DfvRubricPanel } from "./dfv-rubric-panel";
import { ExperimentRegistryPanel } from "./experiment-registry-panel";

const X = messages.Experiments;
const R = messages.DfvRubric;
const BASE = "/api/ventures/v1";

const VERSION = {
  id: "v1",
  version_no: 1,
  assumption_tested: "",
  method_type: "concierge_pilot",
  method: "",
  participants: "",
  sample_size: 5,
  metric: "Landlords retained",
  unit: "landlords",
  comparator: "at_least" as const,
  pass_threshold: 3,
  fail_threshold: 1,
  critical: true,
  duration_weeks: 4,
  budget: "",
  stop_rule: "Stop on safety incident",
  amendment_reason: null,
  created_at: "2026-12-29T00:00:00Z",
};

const EXPERIMENT: RegisteredExperiment = {
  id: "x1",
  key: "E-001",
  title: "Concierge pilot",
  hypothesis_id: null,
  state: "running",
  source: "ai_plan",
  source_ref: "a1",
  registered_at: "2026-12-29T00:00:00Z",
  current: VERSION,
  versions: [VERSION],
  registration_gaps: [],
  allowed_transitions: ["cancelled"],
  outcome: "inconclusive",
  outcome_reason: "insufficient_sample",
  rule_version: "2027.1",
  observations: [
    { id: "o1", version_no: 1, value: 4, sample_n: 2, notes: "", evidence_id: "e1", evidence_origin: "direct_interview",
      counts: true, created_at: "2026-12-29T00:00:00Z" },
    { id: "o2", version_no: 1, value: 5, sample_n: 5, notes: "", evidence_id: "e2", evidence_origin: "synthetic_dialogue",
      counts: false, created_at: "2026-12-29T00:00:00Z" },
  ],
};

const SUMMARY = {
  rule_version: "2027.1",
  total: 1,
  drafts: 0,
  counts: { passed: 0, failed: 0, inconclusive: 1, not_run: 0 },
  critical: [],
};

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("ExperimentRegistryPanel", () => {
  it("labels typed-in plan results unverified and offers to register plan experiments", async () => {
    const fetchMock = stubApi({
      [`${BASE}/experiments`]: { body: { rule_version: "2027.1", summary: SUMMARY, experiments: [EXPERIMENT] } },
      [`${BASE}/experiments/import-plan`]: { status: 201, body: { created: [] } },
      [`${BASE}/evidence`]: { body: [] },
      [`${BASE}/gates`]: { body: { policy_version: "2027.1", faculty_review: "not_configured", gates: [] } },
    });
    renderWithProviders(
      <ExperimentRegistryPanel
        ventureId="v1"
        planExperiments={[{ id: "a1", title: "Concierge pilot" }, { id: "a2", title: "Pricing test" }]}
        legacyResultIds={["a1"]}
      />,
    );

    expect(screen.getByTestId("legacy-unverified")).toHaveTextContent("1 result typed into the plan above is unverified");
    await screen.findByTestId("experiment-item"); // the registry has loaded
    const toRegister = screen.getByTestId("plan-to-register");
    expect(toRegister).toHaveTextContent("Pricing test");
    expect(toRegister).not.toHaveTextContent("Concierge pilot"); // already in the registry
    fireEvent.click(within(toRegister).getByRole("button", { name: X.import }));
    await waitFor(() => expect(requestBody(fetchMock, `${BASE}/experiments/import-plan`)).toEqual({ experiment_ids: ["a2"] }));
  });

  it("shows the outcome, the sample rule and which observations don't count", async () => {
    stubApi({
      [`${BASE}/experiments`]: { body: { rule_version: "2027.1", summary: SUMMARY, experiments: [EXPERIMENT] } },
      [`${BASE}/evidence`]: { body: [] },
    });
    renderWithProviders(<ExperimentRegistryPanel ventureId="v1" planExperiments={[]} legacyResultIds={[]} />);

    const item = await screen.findByTestId("experiment-item");
    expect(within(item).getByTestId("experiment-outcome")).toHaveTextContent(`${X.outcomes.inconclusive} · ${X.insufficientSample}`);
    expect(item).toHaveTextContent(X.critical);
    expect(item).toHaveTextContent(`(${X.notCounted})`);
    expect(within(item).getByTestId("observation-form")).toHaveTextContent(X.observationRule);
  });

  it("amending a registered protocol needs a reason and creates a new version", async () => {
    const fetchMock = stubApi({
      [`${BASE}/experiments`]: { body: { rule_version: "2027.1", summary: SUMMARY, experiments: [EXPERIMENT] } },
      [`${BASE}/experiments/x1/versions`]: { status: 201, body: EXPERIMENT },
      [`${BASE}/evidence`]: { body: [] },
      [`${BASE}/gates`]: { body: { policy_version: "2027.1", faculty_review: "not_configured", gates: [] } },
    });
    renderWithProviders(<ExperimentRegistryPanel ventureId="v1" planExperiments={[]} legacyResultIds={[]} />);

    const item = await screen.findByTestId("experiment-item");
    fireEvent.click(within(item).getByRole("button", { name: X.amend }));
    const form = within(item).getByTestId("amend-form");
    expect(form).toHaveTextContent(X.amendNote);
    const save = within(form).getByRole("button", { name: X.saveVersion });
    expect(save).toBeDisabled();
    fireEvent.change(within(form).getByLabelText(X.fields.pass_threshold), { target: { value: "2" } });
    fireEvent.change(within(form).getByLabelText(X.amendmentReason), { target: { value: "Only 4 landlords joined" } });
    fireEvent.click(save);
    await waitFor(() =>
      expect(requestBody(fetchMock, `${BASE}/experiments/x1/versions`)).toMatchObject({
        pass_threshold: 2,
        amendment_reason: "Only 4 landlords joined",
      }),
    );
  });
});

const RUBRIC: DfvRubricResult = {
  rubric: { key: "dfv-2027.1", dimensions: {} },
  kind: "rubric_score",
  dimensions: { desirability: 100, feasibility: null, viability: null },
  overall: 100,
  coverage: { supported: 0, total: 12, ratio: 0 },
  unknown: 8,
  unsupported: 4,
  assessed: true,
  criteria: [
    { dimension: "desirability", criterion: "demand_evidence", rating: "strong", status: "unsupported", assessor_kind: "ai",
      rationale: "", reason: null, evidence_ids: [], qualifying_evidence: 0, assessed_at: "2026-12-29T00:00:00Z" },
  ],
  history: [
    { id: "h1", criterion: "demand_evidence", rating: "strong", assessor_kind: "ai", reason: null, rationale: "",
      evidence_ids: [], created_at: "2026-12-29T00:00:00Z" },
  ],
};

describe("DfvRubricPanel", () => {
  it("keeps score and coverage apart and marks an AI-only rating unsupported", async () => {
    stubApi({ [`${BASE}/dfv-rubric`]: { body: RUBRIC } });
    renderWithProviders(<DfvRubricPanel ventureId="v1" hasAiAssessment />);

    expect(await screen.findByTestId("dfv-overall")).toHaveTextContent("100");
    expect(screen.getByTestId("dfv-coverage")).toHaveTextContent("0 / 12");
    expect(screen.getByTestId("dfv-scores")).toHaveTextContent(R.notProbability);
    expect(screen.getByTestId("dfv-scores")).toHaveTextContent("8 criteria are unknown");
    const row = screen.getByTestId("criterion-demand_evidence");
    expect(row).toHaveTextContent(R.statuses.unsupported);
    expect(row).toHaveTextContent(R.assessors.ai);
  });

  it("re-rates a criterion with a reason and evidence", async () => {
    const fetchMock = stubApi({
      [`${BASE}/dfv-rubric`]: { body: RUBRIC },
      [`${BASE}/dfv-rubric/assessments`]: { status: 201, body: RUBRIC },
      [`${BASE}/evidence`]: {
        body: [{ id: "e1", statement: "8 interviews", qualifies: true, review_state: "reviewed", origin: "direct_interview",
                 origin_group: "real" }],
      },
      [`${BASE}/gates`]: { body: { policy_version: "2027.1", faculty_review: "not_configured", gates: [] } },
    });
    renderWithProviders(<DfvRubricPanel ventureId="v1" hasAiAssessment={false} />);

    const row = await screen.findByTestId("criterion-demand_evidence");
    fireEvent.click(within(row).getByRole("button", { name: R.rerate }));
    const save = screen.getByRole("button", { name: R.saveRating });
    expect(save).toBeDisabled();
    fireEvent.change(screen.getByLabelText(R.rating), { target: { value: "moderate" } });
    fireEvent.change(screen.getByLabelText(R.reason), { target: { value: "3 of 8 asked for it" } });
    fireEvent.click(await screen.findByRole("checkbox"));
    fireEvent.click(save);
    await waitFor(() =>
      expect(requestBody(fetchMock, `${BASE}/dfv-rubric/assessments`)).toEqual({
        criterion: "demand_evidence",
        rating: "moderate",
        reason: "3 of 8 asked for it",
        evidence_ids: ["e1"],
      }),
    );
  });
});
