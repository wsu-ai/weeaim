// EEAIM v2.0: evidence ledger, hypothesis registry and Stage 15 decision
// dossier. Every rule (what counts as evidence, which state changes and
// decision choices are allowed) is enforced by the server; the UI only
// shows the server's answers and refusal reasons.

import { ApiError } from "@/lib/api";

const API_URL = process.env.NEXT_PUBLIC_API_URL ?? "";

/** An ApiError that also carries the server's list of reasons, e.g. a refused hypothesis transition. */
export class RefusedError extends ApiError {
  constructor(
    message: string,
    status: number,
    detail: string | null,
    readonly reasons: string[],
  ) {
    super(message, status, detail);
  }
}

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const response = await fetch(`${API_URL}${path}`, {
    ...init,
    credentials: "include",
    headers: { "Content-Type": "application/json" },
  });
  if (!response.ok) {
    let detail: string | null = null;
    let reasons: string[] = [];
    try {
      const body = await response.json();
      if (typeof body?.detail === "string") {
        detail = body.detail;
      } else if (body?.detail && typeof body.detail === "object" && !Array.isArray(body.detail)) {
        detail = typeof body.detail.detail === "string" ? body.detail.detail : null;
        const list = body.detail.problems ?? body.detail.reasons;
        if (Array.isArray(list)) reasons = list.map(String);
      }
    } catch {
      // Not JSON -- the status alone will do.
    }
    throw new RefusedError(`Request failed: ${response.status}`, response.status, detail, reasons);
  }
  return response.status === 204 ? (undefined as T) : response.json();
}

const post = <T>(path: string, body: unknown) => request<T>(path, { method: "POST", body: JSON.stringify(body) });

// --- Evidence ledger ---------------------------------------------------------

/** Origins a founder can record. Synthetic and AI origins are set only by the server. */
export const CLIENT_ORIGINS = [
  "direct_interview",
  "survey",
  "observed_behavior",
  "transaction",
  "operational_measurement",
  "secondary_source",
  "student_estimate",
] as const;
export type ClientOrigin = (typeof CLIENT_ORIGINS)[number];
export type EvidenceOrigin = ClientOrigin | "synthetic_dialogue" | "ai_assumption" | "ai_derived";
export type OriginGroup = "real" | "synthetic" | "ai" | "secondary" | "estimate";
export type ReviewState = "unreviewed" | "reviewed" | "rejected" | "withdrawn";

export type Evidence = {
  id: string;
  origin: EvidenceOrigin;
  origin_group: OriginGroup;
  review_state: ReviewState;
  /** Reviewed and of a real origin: the only evidence that can validate a claim. */
  qualifies: boolean;
  statement: string;
  source_title: string | null;
  source_url: string | null;
  publisher: string | null;
  excerpt: string | null;
  published_at: string | null;
  accessed_at: string | null;
  observed_at: string | null;
  geography: string | null;
  method: string | null;
  sample_size: number | null;
  persona_id: string | null;
  respondent_id: string | null;
  consent_id: string | null;
  derived_from_id: string | null;
  review_note: string | null;
  reviewed_at: string | null;
  row_version: number;
  created_at: string;
  updated_at: string;
};

export type EvidenceCreate = {
  origin: ClientOrigin;
  statement: string;
  source_title?: string | null;
  source_url?: string | null;
  observed_at?: string | null;
  geography?: string | null;
  method?: string | null;
  sample_size?: number | null;
  respondent_id?: string | null;
  consent_id?: string | null;
};

const base = (ventureId: string) => `/api/ventures/${ventureId}`;

export const listEvidence = (ventureId: string) => request<Evidence[]>(`${base(ventureId)}/evidence`);
export const createEvidence = (ventureId: string, body: EvidenceCreate) =>
  post<Evidence>(`${base(ventureId)}/evidence`, body);
export const reviewEvidence = (ventureId: string, evidenceId: string, state: "reviewed" | "rejected", note?: string) =>
  post<Evidence>(`${base(ventureId)}/evidence/${evidenceId}/review`, { state, note: note ?? null });
export const withdrawEvidence = (ventureId: string, evidenceId: string, note?: string) =>
  post<Evidence>(`${base(ventureId)}/evidence/${evidenceId}/withdraw`, { note: note ?? null });
export const linkEvidence = (
  ventureId: string,
  evidenceId: string,
  hypothesisId: string,
  polarity: Polarity,
  rationale = "",
) => post(`${base(ventureId)}/evidence/${evidenceId}/links`, { hypothesis_id: hypothesisId, polarity, rationale });
/** Saves a persona-chat insight as practice evidence: always synthetic, never validating. */
export const savePersonaEvidence = (ventureId: string, personaId: string, statement: string, excerpt?: string) =>
  post<Evidence>(`${base(ventureId)}/personas/${personaId}/evidence`, { statement, excerpt: excerpt ?? null });

// --- Hypothesis registry -------------------------------------------------------

export type Polarity = "supports" | "contradicts" | "contextualizes";
export type HypothesisState =
  | "draft"
  | "ready_to_test"
  | "testing"
  | "supported"
  | "contradicted"
  | "inconclusive"
  | "stale";

export type HypothesisVersion = {
  id: string;
  version_no: number;
  claim: string;
  segment: string;
  metric: string;
  threshold: string;
  falsification_condition: string;
  rationale: string;
  materiality: "low" | "medium" | "high";
  impact: number;
  uncertainty: number;
  risk_score: number;
  revision_reason: string | null;
  created_at: string;
};

export type LinkedEvidence = {
  link_id: string;
  version_no: number;
  polarity: Polarity;
  rationale: string;
  evidence: Evidence;
};

export type Hypothesis = {
  id: string;
  key: string;
  stage_slug: string | null;
  state: HypothesisState;
  current: HypothesisVersion;
  registration_gaps: string[];
  allowed_transitions: HypothesisState[];
  qualifying_supports: number;
  qualifying_contradicts: number;
  evidence: LinkedEvidence[];
  created_at: string;
  updated_at: string;
};

export type HypothesisDetail = Hypothesis & { versions: HypothesisVersion[]; history: LinkedEvidence[] };

export type HypothesisFields = {
  claim: string;
  stage_slug?: string | null;
  segment?: string;
  metric?: string;
  threshold?: string;
  falsification_condition?: string;
  rationale?: string;
  materiality?: "low" | "medium" | "high";
  impact?: number;
  uncertainty?: number;
};

export const hypothesisBacklog = (ventureId: string) =>
  request<{ basis: string; items: Hypothesis[] }>(`${base(ventureId)}/hypotheses/backlog`);
export const getHypothesis = (ventureId: string, hypothesisId: string) =>
  request<HypothesisDetail>(`${base(ventureId)}/hypotheses/${hypothesisId}`);
export const createHypothesis = (ventureId: string, body: HypothesisFields) =>
  post<HypothesisDetail>(`${base(ventureId)}/hypotheses`, body);
export const reviseHypothesis = (ventureId: string, hypothesisId: string, body: HypothesisFields & { revision_reason: string }) =>
  post<HypothesisDetail>(`${base(ventureId)}/hypotheses/${hypothesisId}/versions`, body);
export const transitionHypothesis = (ventureId: string, hypothesisId: string, to: HypothesisState) =>
  post<HypothesisDetail>(`${base(ventureId)}/hypotheses/${hypothesisId}/transition`, { to });

// --- Stage 15 decision -----------------------------------------------------------

export type DecisionChoice = "proceed_pilot" | "validate_further" | "pivot" | "hold" | "stop";
export const DECISION_CHOICES: DecisionChoice[] = ["proceed_pilot", "validate_further", "pivot", "hold", "stop"];

export type RoadmapItem = {
  id?: string;
  task: string;
  owner: string;
  due: string | null;
  cost: number | null;
  success_criterion: string;
  depends_on: string;
};

export type DecisionAnswers = {
  choice: DecisionChoice | null;
  rationale: string;
  residual_risks: string;
  roadmap_items: RoadmapItem[];
  evidence_ids: string[];
  dossier_snapshot?: DecisionDossier | null;
  dossier_hash?: string | null;
  decided_at?: string | null;
};

export type DecisionDossier = {
  generated_at: string;
  stages: { slug: string; status: string }[];
  dfv: { scores: Record<string, number>; verdict: string | null; kind: "rubric_score" } | null;
  dfv_rubric?: {
    overall: number | null;
    dimensions: Record<string, number | null>;
    coverage: { supported: number; total: number; ratio: number };
    unsupported: number;
    unknown: number;
    kind: "rubric_score";
    rubric: string;
  } | null;
  experiments: {
    total: number;
    counts: Record<"passed" | "failed" | "inconclusive" | "not_run", number>;
    decision_signal: string;
    critical: { id: string; title: string; outcome: string }[];
  };
  finance: {
    metrics: Record<string, number | string | boolean | null>;
    unit_economics: Record<string, unknown> | null;
    warnings: string[];
  } | null;
  evidence: {
    total: number;
    qualifying: number;
    by_origin_group: Partial<Record<OriginGroup, number>>;
    by_review_state: Partial<Record<ReviewState, number>>;
  };
  hypotheses: {
    total: number;
    by_state: Partial<Record<HypothesisState, number>>;
    backlog: { key: string; claim: string; state: HypothesisState; risk_score: number }[];
  };
  gates?: GatesResult;
  risks?: { total: number; blocking: { id: string; title: string; lens: string; residual_severity: string; status: string }[] };
  contradictions: { hypothesis: string; evidence_id: string; statement: string; origin: string; qualifies: boolean }[];
  choices: Record<DecisionChoice, { available: boolean; reasons: string[] }>;
  warnings: string[];
};

export const getDecisionDossier = (ventureId: string) => request<DecisionDossier>(`${base(ventureId)}/decision-dossier`);

/** Saves Stage 15. Throws RefusedError with the server's reasons when the choice is unavailable or incomplete. */
export const saveDecision = (ventureId: string, answers: DecisionAnswers, complete: boolean) =>
  request<{ status: string; answers: DecisionAnswers }>(`${base(ventureId)}/stages/decision_roadmap`, {
    method: "PUT",
    body: JSON.stringify({ answers, complete }),
  });

// --- Gates, risk register, respondents (EEAIM v2.0 slice 2) ----------------------

export type GateState = "passed" | "not_ready" | "blocked";
export type Gate = {
  id: "G1" | "G2" | "G3" | "G4" | "G5" | "G6";
  key: string;
  stages: string[];
  state: GateState;
  /** Failed predicates, e.g. "no_real_demand_evidence" or "gate_not_passed:G2". */
  failed: string[];
  evidence_ids?: string[];
  risk_ids?: string[];
  hypotheses?: string[];
};
export type GatesResult = { policy_version: string; faculty_review: "not_configured"; gates: Gate[] };

export const getGates = (ventureId: string) => request<GatesResult>(`${base(ventureId)}/gates`);

export const RISK_LENSES = ["purpose", "people", "profit", "planet", "partnerships"] as const;
export const RISK_CATEGORIES = ["privacy", "safety", "discrimination", "financial", "partner", "other"] as const;
export const SEVERITIES = ["low", "medium", "high", "critical"] as const;
export const RISK_STATUSES = ["open", "mitigated", "accepted", "closed"] as const;

export type RiskFields = {
  title: string;
  description: string;
  stakeholder: string;
  lens: (typeof RISK_LENSES)[number];
  category: (typeof RISK_CATEGORIES)[number];
  severity: (typeof SEVERITIES)[number];
  residual_severity: (typeof SEVERITIES)[number];
  mitigation: string;
  owner: string;
  status: (typeof RISK_STATUSES)[number];
};
export type Risk = RiskFields & { id: string; blocking: boolean; row_version: number; created_at: string; updated_at: string };

export const listRisks = (ventureId: string) => request<Risk[]>(`${base(ventureId)}/risks`);
export const createRisk = (ventureId: string, body: RiskFields) => post<Risk>(`${base(ventureId)}/risks`, body);
export const updateRisk = (ventureId: string, riskId: string, body: RiskFields & { expected_row_version: number }) =>
  request<Risk>(`${base(ventureId)}/risks/${riskId}`, { method: "PATCH", body: JSON.stringify(body) });

export type Eligibility = "eligible" | "ineligible" | "unknown";
export type Consent = {
  id: string;
  respondent_id: string;
  purpose: string;
  scope: string;
  instrument_version: string;
  captured_at: string;
  withdrawn_at: string | null;
  withdrawal_note: string | null;
  active: boolean;
};
export type Respondent = {
  id: string;
  code: string;
  segment: string;
  recruitment_channel: string;
  eligibility: Eligibility;
  eligibility_note: string;
  consents: Consent[];
  has_active_consent: boolean;
  created_at: string;
};

export const listRespondents = (ventureId: string) => request<Respondent[]>(`${base(ventureId)}/respondents`);
export const createRespondent = (
  ventureId: string,
  body: { segment?: string; recruitment_channel?: string; eligibility?: Eligibility },
) => post<Respondent>(`${base(ventureId)}/respondents`, body);
export const updateRespondent = (ventureId: string, respondentId: string, body: { eligibility: Eligibility; eligibility_note?: string }) =>
  request<Respondent>(`${base(ventureId)}/respondents/${respondentId}`, { method: "PATCH", body: JSON.stringify(body) });
export const recordConsent = (
  ventureId: string,
  respondentId: string,
  body: { purpose: string; scope?: string; instrument_version?: string },
) => post<Consent>(`${base(ventureId)}/respondents/${respondentId}/consents`, body);
export const withdrawConsent = (ventureId: string, respondentId: string, consentId: string, note?: string) =>
  post<Consent>(`${base(ventureId)}/respondents/${respondentId}/consents/${consentId}/withdraw`, { note: note ?? null });

// --- Experiment registry (E08) and DFV rubric (E07) ------------------------------

export type ExperimentState = "draft" | "registered" | "running" | "completed" | "cancelled";
export type ExperimentOutcome = "passed" | "failed" | "inconclusive" | "not_run";
export type ExperimentProtocol = {
  assumption_tested: string;
  method_type: string;
  method: string;
  participants: string;
  sample_size: number | null;
  metric: string;
  unit: string;
  comparator: "at_least" | "at_most";
  pass_threshold: number | null;
  fail_threshold: number | null;
  critical: boolean;
  duration_weeks: number | null;
  budget: string;
  stop_rule: string;
};
export type ExperimentVersionRead = ExperimentProtocol & {
  id: string;
  version_no: number;
  amendment_reason: string | null;
  created_at: string;
};
export type RegisteredExperiment = {
  id: string;
  key: string;
  title: string;
  hypothesis_id: string | null;
  state: ExperimentState;
  source: "ai_plan" | "founder";
  source_ref: string | null;
  registered_at: string | null;
  current: ExperimentVersionRead;
  versions: ExperimentVersionRead[];
  registration_gaps: string[];
  allowed_transitions: ExperimentState[];
  outcome: ExperimentOutcome;
  outcome_reason: string | null;
  rule_version: string;
  observations: {
    id: string;
    version_no: number;
    value: number;
    sample_n: number;
    notes: string;
    evidence_id: string;
    evidence_origin: string;
    counts: boolean;
    created_at: string;
  }[];
};
export type RegistrySummary = {
  rule_version: string;
  total: number;
  drafts: number;
  counts: Record<ExperimentOutcome, number>;
  critical: { id: string; key: string; title: string; outcome: ExperimentOutcome; state: ExperimentState }[];
};

export const listExperiments = (ventureId: string) =>
  request<{ rule_version: string; summary: RegistrySummary; experiments: RegisteredExperiment[] }>(
    `${base(ventureId)}/experiments`,
  );
export const createExperiment = (ventureId: string, body: Partial<ExperimentProtocol> & { title: string }) =>
  post<RegisteredExperiment>(`${base(ventureId)}/experiments`, body);
export const importPlanExperiments = (ventureId: string, experimentIds?: string[]) =>
  post<{ created: RegisteredExperiment[] }>(`${base(ventureId)}/experiments/import-plan`, {
    experiment_ids: experimentIds ?? null,
  });
export const amendExperiment = (ventureId: string, experimentId: string, body: ExperimentProtocol & { amendment_reason: string }) =>
  post<RegisteredExperiment>(`${base(ventureId)}/experiments/${experimentId}/versions`, body);
export const transitionExperiment = (ventureId: string, experimentId: string, to: ExperimentState) =>
  post<RegisteredExperiment>(`${base(ventureId)}/experiments/${experimentId}/transition`, { to });
export const recordObservation = (
  ventureId: string,
  experimentId: string,
  body: { evidence_id: string; value: number; sample_n: number; notes?: string },
) => post<RegisteredExperiment>(`${base(ventureId)}/experiments/${experimentId}/observations`, body);

export type DfvRating = "strong" | "moderate" | "weak" | "unknown";
export type DfvCriterionStatus = "supported" | "unsupported" | "unknown" | "stale";
export type DfvRubricResult = {
  rubric: { key: string; dimensions: Record<string, string[]> };
  kind: "rubric_score";
  dimensions: Record<string, number | null>;
  overall: number | null;
  coverage: { supported: number; total: number; ratio: number };
  unknown: number;
  unsupported: number;
  assessed: boolean;
  criteria: {
    dimension: string;
    criterion: string;
    rating: DfvRating;
    status: DfvCriterionStatus;
    assessor_kind: "ai" | "human" | null;
    rationale: string;
    reason: string | null;
    evidence_ids: string[];
    qualifying_evidence: number;
    assessed_at: string | null;
  }[];
  history: {
    id: string;
    criterion: string;
    rating: DfvRating;
    assessor_kind: "ai" | "human";
    reason: string | null;
    rationale: string;
    evidence_ids: string[];
    created_at: string;
  }[];
};

export const getDfvRubric = (ventureId: string) => request<DfvRubricResult>(`${base(ventureId)}/dfv-rubric`);
export const importAiDfv = (ventureId: string) => post<DfvRubricResult>(`${base(ventureId)}/dfv-rubric/import-ai`, {});
export const rateDfvCriterion = (
  ventureId: string,
  body: { criterion: string; rating: DfvRating; reason: string; rationale?: string; evidence_ids?: string[] },
) => post<DfvRubricResult>(`${base(ventureId)}/dfv-rubric/assessments`, body);
