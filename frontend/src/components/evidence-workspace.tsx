"use client";

import { useMutation, useQuery } from "@tanstack/react-query";
import { FlaskConical, Link2, Plus, ShieldCheck } from "lucide-react";
import { useTranslations } from "next-intl";
import { useState } from "react";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import { GatesStrip, RespondentsSection, RiskRegister, useValidationRefresh } from "@/components/validation-panels";
import {
  CLIENT_ORIGINS,
  RefusedError,
  createEvidence,
  createHypothesis,
  hypothesisBacklog,
  linkEvidence,
  listEvidence,
  listRespondents,
  reviewEvidence,
  reviseHypothesis,
  transitionHypothesis,
  withdrawEvidence,
  type ClientOrigin,
  type Evidence,
  type Hypothesis,
  type HypothesisState,
  type OriginGroup,
  type Polarity,
} from "@/lib/evidence-api";

// Display only: which state changes to offer. The server decides whether
// each one is allowed and says why not.
const NEXT_STATES: Record<HypothesisState, HypothesisState[]> = {
  draft: ["ready_to_test"],
  ready_to_test: ["testing", "draft"],
  testing: ["supported", "contradicted", "inconclusive"],
  supported: ["testing"],
  contradicted: ["testing"],
  inconclusive: ["testing"],
  stale: ["testing", "ready_to_test"],
};

const GROUP_STYLE: Record<OriginGroup, string> = {
  real: "border-green-300 bg-green-50 text-green-900",
  synthetic: "border-purple-300 bg-purple-50 text-purple-900",
  ai: "border-sky-300 bg-sky-50 text-sky-900",
  secondary: "border-slate-300 bg-slate-50 text-slate-800",
  estimate: "border-amber-300 bg-amber-50 text-amber-900",
};

const SELECT = "border-input h-8 rounded-md border bg-white px-2 text-sm";

// Every change here can move gates, risks and the Stage 15 dossier.
const useRefresh = useValidationRefresh;

// Stages a hypothesis can belong to (gates G1/G2 read these tags).
const HYPOTHESIS_STAGES = [
  "problem_definition",
  "customer_definition",
  "existing_alternatives",
  "value_proposition",
  "market_evidence",
  "competitive_position",
  "mvp",
  "business_model",
  "validation_plan",
  "financial_analysis",
  "marketing_plan",
] as const;

/** The founder's evidence ledger and hypothesis registry (EEAIM v2.0, SRS E01/E02). */
export function EvidenceWorkspace({ ventureId, defaultOpen = false }: { ventureId: string; defaultOpen?: boolean }) {
  const t = useTranslations("Evidence");
  return (
    <details className="rounded-lg border bg-white p-4" open={defaultOpen} data-testid="evidence-workspace">
      <summary className="flex cursor-pointer items-center gap-2 font-semibold">
        <ShieldCheck aria-hidden className="size-5 text-green-700" />
        {t("workspaceTitle")}
      </summary>
      <p className="text-muted-foreground mt-2 text-sm">{t("workspaceIntro")}</p>
      <div className="mt-4 flex flex-col gap-6">
        <GatesStrip ventureId={ventureId} />
        <HypothesisRegistry ventureId={ventureId} />
        <EvidenceLedger ventureId={ventureId} />
        <RespondentsSection ventureId={ventureId} />
        <RiskRegister ventureId={ventureId} />
      </div>
    </details>
  );
}

// --- Evidence ledger ---------------------------------------------------------

export function OriginBadge({ evidence }: { evidence: Pick<Evidence, "origin" | "origin_group"> }) {
  const t = useTranslations("Evidence");
  return (
    <span
      className={`inline-flex items-center rounded-full border px-2 py-0.5 text-xs font-medium ${GROUP_STYLE[evidence.origin_group]}`}
      data-testid="origin-badge"
    >
      {t(`groups.${evidence.origin_group}`)} · {t(`origins.${evidence.origin}`)}
    </span>
  );
}

function EvidenceLedger({ ventureId }: { ventureId: string }) {
  const t = useTranslations("Evidence");
  const refresh = useRefresh(ventureId);
  const evidenceQuery = useQuery({ queryKey: ["evidence", ventureId], queryFn: () => listEvidence(ventureId) });
  const hypothesesQuery = useQuery({ queryKey: ["hypotheses", ventureId], queryFn: () => hypothesisBacklog(ventureId) });

  const [origin, setOrigin] = useState<ClientOrigin>("direct_interview");
  const [statement, setStatement] = useState("");
  const [method, setMethod] = useState("");
  const [observedAt, setObservedAt] = useState("");
  const [sampleSize, setSampleSize] = useState("");
  const [sourceUrl, setSourceUrl] = useState("");
  const [respondentId, setRespondentId] = useState("");
  const [consentId, setConsentId] = useState("");
  const respondentsQuery = useQuery({ queryKey: ["respondents", ventureId], queryFn: () => listRespondents(ventureId) });
  const isInterview = origin === "direct_interview";
  const respondent = (respondentsQuery.data ?? []).find((r) => r.id === respondentId);
  const activeConsents = respondent?.consents.filter((c) => c.active) ?? [];

  const addMutation = useMutation({
    mutationFn: () =>
      createEvidence(ventureId, {
        origin,
        statement: statement.trim(),
        method: method.trim() || null,
        observed_at: observedAt || null,
        sample_size: sampleSize === "" ? null : Number(sampleSize),
        source_url: sourceUrl.trim() || null,
        respondent_id: isInterview && respondentId ? respondentId : null,
        consent_id: isInterview && respondentId && consentId ? consentId : null,
      }),
    onSuccess: () => {
      setStatement("");
      setMethod("");
      setObservedAt("");
      setSampleSize("");
      setSourceUrl("");
      setRespondentId("");
      setConsentId("");
      refresh();
    },
  });

  const records = evidenceQuery.data ?? [];
  return (
    <section aria-labelledby="evidence-ledger-title" className="flex flex-col gap-3">
      <h3 id="evidence-ledger-title" className="font-semibold">
        {t("ledgerTitle")}
      </h3>
      <p className="text-muted-foreground text-xs">{t("ledgerRule")}</p>

      <form
        className="flex flex-col gap-2 rounded-md border bg-slate-50/60 p-3"
        onSubmit={(e) => {
          e.preventDefault();
          if (statement.trim()) addMutation.mutate();
        }}
      >
        <div className="flex flex-wrap gap-2">
          <label className="flex flex-col gap-1 text-xs font-medium">
            {t("originLabel")}
            <select className={SELECT} value={origin} onChange={(e) => setOrigin(e.target.value as ClientOrigin)}>
              {CLIENT_ORIGINS.map((o) => (
                <option key={o} value={o}>
                  {t(`origins.${o}`)}
                </option>
              ))}
            </select>
          </label>
          <label className="flex flex-col gap-1 text-xs font-medium">
            {t("observedAt")}
            <Input type="date" className="h-8 w-40" value={observedAt} onChange={(e) => setObservedAt(e.target.value)} />
          </label>
          <label className="flex flex-col gap-1 text-xs font-medium">
            {t("sampleSize")}
            <Input type="number" min={0} className="h-8 w-24" value={sampleSize} onChange={(e) => setSampleSize(e.target.value)} />
          </label>
        </div>
        {isInterview && (
          <div className="flex flex-col gap-1 rounded-md border border-sky-200 bg-sky-50 p-2" data-testid="interview-respondent">
            <div className="flex flex-wrap gap-2">
              <label className="flex flex-col gap-1 text-xs font-medium">
                {t("respondent")}
                <select
                  className={SELECT}
                  value={respondentId}
                  onChange={(e) => {
                    setRespondentId(e.target.value);
                    const next = (respondentsQuery.data ?? []).find((r) => r.id === e.target.value);
                    setConsentId(next?.consents.find((c) => c.active)?.id ?? "");
                  }}
                >
                  <option value="">{t("noRespondent")}</option>
                  {(respondentsQuery.data ?? []).map((r) => (
                    <option key={r.id} value={r.id}>
                      {r.code}
                      {r.segment ? ` — ${r.segment}` : ""}
                    </option>
                  ))}
                </select>
              </label>
              {respondent && (
                <label className="flex flex-col gap-1 text-xs font-medium">
                  {t("consent")}
                  <select className={SELECT} value={consentId} onChange={(e) => setConsentId(e.target.value)}>
                    <option value="">{t("noConsent")}</option>
                    {activeConsents.map((c) => (
                      <option key={c.id} value={c.id}>
                        {c.purpose}
                      </option>
                    ))}
                  </select>
                </label>
              )}
            </div>
            <p className="text-xs text-sky-900">{t("interviewRule")}</p>
          </div>
        )}
        <label className="flex flex-col gap-1 text-xs font-medium">
          {t("statement")}
          <Textarea rows={2} value={statement} onChange={(e) => setStatement(e.target.value)} maxLength={4000} />
        </label>
        <div className="flex flex-wrap gap-2">
          <label className="flex min-w-48 flex-1 flex-col gap-1 text-xs font-medium">
            {t("method")}
            <Input className="h-8" value={method} onChange={(e) => setMethod(e.target.value)} maxLength={300} />
          </label>
          <label className="flex min-w-48 flex-1 flex-col gap-1 text-xs font-medium">
            {t("sourceUrl")}
            <Input className="h-8" value={sourceUrl} onChange={(e) => setSourceUrl(e.target.value)} maxLength={2000} />
          </label>
        </div>
        <div className="flex items-center gap-2">
          <Button type="submit" size="sm" disabled={!statement.trim() || addMutation.isPending}>
            <Plus aria-hidden className="size-4" />
            {t("addEvidence")}
          </Button>
          {addMutation.isError && (
            <span role="alert" className="text-sm text-red-800">
              {t("saveFailed")}
            </span>
          )}
        </div>
      </form>

      {records.length === 0 ? (
        <p className="text-muted-foreground text-sm">{t("noEvidence")}</p>
      ) : (
        <ul className="flex flex-col gap-2">
          {records.map((record) => (
            <EvidenceItem
              key={record.id}
              ventureId={ventureId}
              record={record}
              hypotheses={hypothesesQuery.data?.items ?? []}
              onChanged={refresh}
            />
          ))}
        </ul>
      )}
    </section>
  );
}

function EvidenceItem({
  ventureId,
  record,
  hypotheses,
  onChanged,
}: {
  ventureId: string;
  record: Evidence;
  hypotheses: Hypothesis[];
  onChanged: () => void;
}) {
  const t = useTranslations("Evidence");
  const [hypothesisId, setHypothesisId] = useState("");
  const [polarity, setPolarity] = useState<Polarity>("supports");
  const review = useMutation({
    mutationFn: (state: "reviewed" | "rejected") => reviewEvidence(ventureId, record.id, state),
    onSuccess: onChanged,
  });
  const withdraw = useMutation({ mutationFn: () => withdrawEvidence(ventureId, record.id), onSuccess: onChanged });
  const link = useMutation({
    mutationFn: () => linkEvidence(ventureId, record.id, hypothesisId, polarity),
    onSuccess: () => {
      setHypothesisId("");
      onChanged();
    },
  });
  const withdrawn = record.review_state === "withdrawn";

  return (
    <li className={`flex flex-col gap-2 rounded-md border p-3 text-sm ${withdrawn ? "opacity-60" : ""}`} data-testid="evidence-item">
      <div className="flex flex-wrap items-center gap-2">
        <OriginBadge evidence={record} />
        <span className="text-muted-foreground text-xs">{t(`review.${record.review_state}`)}</span>
        {record.qualifies ? (
          <span className="text-xs font-semibold text-green-800">{t("qualifies")}</span>
        ) : (
          <span className="text-muted-foreground text-xs">{t("doesNotQualify")}</span>
        )}
      </div>
      <p className={withdrawn ? "line-through" : ""}>{record.statement}</p>
      {(record.method || record.observed_at || record.sample_size !== null) && (
        <p className="text-muted-foreground text-xs">
          {[record.method, record.observed_at, record.sample_size !== null ? t("sampleN", { n: record.sample_size }) : null]
            .filter(Boolean)
            .join(" · ")}
        </p>
      )}
      {!withdrawn && (
        <div className="flex flex-wrap items-center gap-2">
          {record.review_state !== "reviewed" && (
            <Button size="sm" variant="outline" disabled={review.isPending} onClick={() => review.mutate("reviewed")}>
              {t("markReviewed")}
            </Button>
          )}
          {record.review_state !== "rejected" && (
            <Button size="sm" variant="outline" disabled={review.isPending} onClick={() => review.mutate("rejected")}>
              {t("reject")}
            </Button>
          )}
          <Button size="sm" variant="ghost" disabled={withdraw.isPending} onClick={() => withdraw.mutate()}>
            {t("withdraw")}
          </Button>
          {hypotheses.length > 0 && (
            <span className="flex flex-wrap items-center gap-1">
              <select
                aria-label={t("linkTo")}
                className={SELECT}
                value={hypothesisId}
                onChange={(e) => setHypothesisId(e.target.value)}
              >
                <option value="">{t("linkTo")}</option>
                {hypotheses.map((h) => (
                  <option key={h.id} value={h.id}>
                    {h.key} — {h.current.claim.slice(0, 60)}
                  </option>
                ))}
              </select>
              <select
                aria-label={t("polarityLabel")}
                className={SELECT}
                value={polarity}
                onChange={(e) => setPolarity(e.target.value as Polarity)}
              >
                {(["supports", "contradicts", "contextualizes"] as Polarity[]).map((p) => (
                  <option key={p} value={p}>
                    {t(`polarity.${p}`)}
                  </option>
                ))}
              </select>
              <Button size="sm" variant="outline" disabled={!hypothesisId || link.isPending} onClick={() => link.mutate()}>
                <Link2 aria-hidden className="size-4" />
                {t("link")}
              </Button>
            </span>
          )}
        </div>
      )}
      {review.error instanceof RefusedError && review.error.reasons.length > 0 ? (
        <ul role="alert" className="list-disc pl-5 text-xs text-red-800" data-testid="review-refused">
          {review.error.reasons.map((code) => (
            <li key={code}>{t.has(`reasons.${code}`) ? t(`reasons.${code}`) : code}</li>
          ))}
        </ul>
      ) : (
        (review.isError || withdraw.isError || link.isError) && (
          <p role="alert" className="text-xs text-red-800">
            {link.error instanceof RefusedError && link.error.detail === "evidence_already_linked"
              ? t("alreadyLinked")
              : t("saveFailed")}
          </p>
        )
      )}
    </li>
  );
}

// --- Hypothesis registry --------------------------------------------------------

function HypothesisRegistry({ ventureId }: { ventureId: string }) {
  const t = useTranslations("Evidence");
  const refresh = useRefresh(ventureId);
  const backlogQuery = useQuery({ queryKey: ["hypotheses", ventureId], queryFn: () => hypothesisBacklog(ventureId) });
  const empty = { claim: "", stage_slug: "", metric: "", threshold: "", falsification_condition: "", impact: 3, uncertainty: 3 };
  const [form, setForm] = useState(empty);
  const createMutation = useMutation({
    mutationFn: () => createHypothesis(ventureId, { ...form, claim: form.claim.trim(), stage_slug: form.stage_slug || null }),
    onSuccess: () => {
      setForm(empty);
      refresh();
    },
  });
  const items = backlogQuery.data?.items ?? [];

  return (
    <section aria-labelledby="hypothesis-registry-title" className="flex flex-col gap-3">
      <h3 id="hypothesis-registry-title" className="flex items-center gap-2 font-semibold">
        <FlaskConical aria-hidden className="size-4" />
        {t("registryTitle")}
      </h3>
      <p className="text-muted-foreground text-xs">{t("backlogBasis")}</p>

      <form
        className="flex flex-col gap-2 rounded-md border bg-slate-50/60 p-3"
        onSubmit={(e) => {
          e.preventDefault();
          if (form.claim.trim()) createMutation.mutate();
        }}
      >
        <label className="flex flex-col gap-1 text-xs font-medium">
          {t("claim")}
          <Textarea rows={2} value={form.claim} maxLength={2000} onChange={(e) => setForm({ ...form, claim: e.target.value })} />
        </label>
        <div className="grid gap-2 sm:grid-cols-3">
          {(["metric", "threshold", "falsification_condition"] as const).map((field) => (
            <label key={field} className="flex flex-col gap-1 text-xs font-medium">
              {t(`fields.${field}`)}
              <Input className="h-8" value={form[field]} onChange={(e) => setForm({ ...form, [field]: e.target.value })} />
            </label>
          ))}
        </div>
        <div className="flex flex-wrap items-end gap-2">
          <label className="flex flex-col gap-1 text-xs font-medium">
            {t("stageLabel")}
            <select className={SELECT} value={form.stage_slug} onChange={(e) => setForm({ ...form, stage_slug: e.target.value })}>
              <option value="">{t("noStage")}</option>
              {HYPOTHESIS_STAGES.map((slug) => (
                <option key={slug} value={slug}>
                  {t(`stages.${slug}`)}
                </option>
              ))}
            </select>
          </label>
          {(["impact", "uncertainty"] as const).map((field) => (
            <label key={field} className="flex flex-col gap-1 text-xs font-medium">
              {t(`fields.${field}`)}
              <select className={SELECT} value={form[field]} onChange={(e) => setForm({ ...form, [field]: Number(e.target.value) })}>
                {[1, 2, 3, 4, 5].map((n) => (
                  <option key={n} value={n}>
                    {n}
                  </option>
                ))}
              </select>
            </label>
          ))}
          <Button type="submit" size="sm" disabled={!form.claim.trim() || createMutation.isPending}>
            <Plus aria-hidden className="size-4" />
            {t("addHypothesis")}
          </Button>
        </div>
        {createMutation.isError && (
          <p role="alert" className="text-sm text-red-800">
            {t("saveFailed")}
          </p>
        )}
      </form>

      {items.length === 0 ? (
        <p className="text-muted-foreground text-sm">{t("noHypotheses")}</p>
      ) : (
        <ol className="flex flex-col gap-2">
          {items.map((hypothesis) => (
            <HypothesisItem key={hypothesis.id} ventureId={ventureId} hypothesis={hypothesis} onChanged={refresh} />
          ))}
        </ol>
      )}
    </section>
  );
}

function HypothesisItem({
  ventureId,
  hypothesis,
  onChanged,
}: {
  ventureId: string;
  hypothesis: Hypothesis;
  onChanged: () => void;
}) {
  const t = useTranslations("Evidence");
  const [revising, setRevising] = useState(false);
  const [claim, setClaim] = useState(hypothesis.current.claim);
  const [reason, setReason] = useState("");
  const transition = useMutation({
    mutationFn: (to: HypothesisState) => transitionHypothesis(ventureId, hypothesis.id, to),
    onSuccess: onChanged,
  });
  const revise = useMutation({
    mutationFn: () =>
      reviseHypothesis(ventureId, hypothesis.id, {
        claim: claim.trim(),
        segment: hypothesis.current.segment,
        metric: hypothesis.current.metric,
        threshold: hypothesis.current.threshold,
        falsification_condition: hypothesis.current.falsification_condition,
        rationale: hypothesis.current.rationale,
        materiality: hypothesis.current.materiality,
        impact: hypothesis.current.impact,
        uncertainty: hypothesis.current.uncertainty,
        revision_reason: reason.trim(),
      }),
    onSuccess: () => {
      setRevising(false);
      setReason("");
      onChanged();
    },
  });
  const refused = transition.error instanceof RefusedError ? transition.error.reasons : [];

  return (
    <li className="flex flex-col gap-2 rounded-md border p-3 text-sm" data-testid="hypothesis-item">
      <div className="flex flex-wrap items-center gap-2">
        <span className="font-mono text-xs font-semibold">{hypothesis.key}</span>
        <span className="rounded-full border px-2 py-0.5 text-xs" data-testid="hypothesis-state">
          {t(`states.${hypothesis.state}`)}
        </span>
        {hypothesis.stage_slug && t.has(`stages.${hypothesis.stage_slug}`) && (
          <span className="text-muted-foreground text-xs">{t(`stages.${hypothesis.stage_slug}`)}</span>
        )}
        <span className="text-muted-foreground text-xs">
          {t("riskScore", { score: hypothesis.current.risk_score })} · {t("versionN", { n: hypothesis.current.version_no })}
        </span>
      </div>
      <p>{hypothesis.current.claim}</p>
      {hypothesis.registration_gaps.length > 0 && (
        <p className="text-xs text-amber-800">
          {t("gaps", { fields: hypothesis.registration_gaps.map((g) => t(`fields.${g}`)).join(", ") })}
        </p>
      )}
      {hypothesis.evidence.length > 0 && (
        <ul className="flex flex-col gap-1 border-l-2 pl-2 text-xs">
          {hypothesis.evidence.map((linked) => (
            <li key={linked.link_id} className={linked.polarity === "contradicts" ? "text-red-800" : ""}>
              <strong>{t(`polarity.${linked.polarity}`)}:</strong> {linked.evidence.statement.slice(0, 140)}{" "}
              <OriginBadge evidence={linked.evidence} />
              {!linked.evidence.qualifies && <span className="text-muted-foreground"> ({t("doesNotQualify")})</span>}
            </li>
          ))}
        </ul>
      )}
      <div className="flex flex-wrap items-center gap-2">
        {NEXT_STATES[hypothesis.state].map((to) => (
          <Button key={to} size="sm" variant="outline" disabled={transition.isPending} onClick={() => transition.mutate(to)}>
            {t(`moveTo.${to}`)}
          </Button>
        ))}
        <Button size="sm" variant="ghost" onClick={() => setRevising((v) => !v)}>
          {t("revise")}
        </Button>
      </div>
      {refused.length > 0 && (
        <ul role="alert" className="list-disc pl-5 text-xs text-red-800" data-testid="transition-refused">
          {refused.map((code) => (
            <li key={code}>{reasonText(t, code)}</li>
          ))}
        </ul>
      )}
      {revising && (
        <div className="flex flex-col gap-2 rounded-md bg-slate-50 p-2">
          <label className="flex flex-col gap-1 text-xs font-medium">
            {t("claim")}
            <Textarea rows={2} value={claim} onChange={(e) => setClaim(e.target.value)} />
          </label>
          <label className="flex flex-col gap-1 text-xs font-medium">
            {t("revisionReason")}
            <Input className="h-8" value={reason} onChange={(e) => setReason(e.target.value)} maxLength={500} />
          </label>
          <p className="text-muted-foreground text-xs">{t("revisionNote")}</p>
          <Button size="sm" className="self-start" disabled={!claim.trim() || !reason.trim() || revise.isPending} onClick={() => revise.mutate()}>
            {t("saveRevision")}
          </Button>
        </div>
      )}
    </li>
  );
}

/** Server refusal codes, e.g. "missing:metric" or "no_qualifying_supporting_evidence". */
function reasonText(t: ReturnType<typeof useTranslations<"Evidence">>, code: string): string {
  if (code.startsWith("missing:")) return t("reasons.missing", { field: t(`fields.${code.slice(8)}`) });
  if (code.startsWith("transition_not_allowed")) return t("reasons.transition_not_allowed");
  return t.has(`reasons.${code}`) ? t(`reasons.${code}`) : code;
}
