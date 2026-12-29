"use client";

import { useMutation, useQuery } from "@tanstack/react-query";
import { ClipboardCheck, Plus } from "lucide-react";
import { useTranslations } from "next-intl";
import { useState } from "react";

import { useValidationRefresh } from "@/components/validation-panels";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import {
  RefusedError,
  amendExperiment,
  createExperiment,
  importPlanExperiments,
  listEvidence,
  listExperiments,
  recordObservation,
  transitionExperiment,
  type ExperimentOutcome,
  type ExperimentProtocol,
  type ExperimentState,
  type RegisteredExperiment,
} from "@/lib/evidence-api";

const OUTCOME_STYLE: Record<ExperimentOutcome, string> = {
  passed: "border-green-300 bg-green-50 text-green-900",
  failed: "border-red-300 bg-red-50 text-red-900",
  inconclusive: "border-amber-300 bg-amber-50 text-amber-900",
  not_run: "border-slate-300 bg-white text-slate-700",
};

export type PlanExperimentRef = { id: string; title: string };

/**
 * Stage 12: the experiment registry (SRS E08). Only registered experiments
 * whose observations rest on reviewed, real evidence count for gate G4 and
 * Stage 15; results typed into the AI plan are shown as unverified.
 */
export function ExperimentRegistryPanel({
  ventureId,
  planExperiments,
  legacyResultIds,
}: {
  ventureId: string;
  planExperiments: PlanExperimentRef[];
  legacyResultIds: string[];
}) {
  const t = useTranslations("Experiments");
  const refresh = useValidationRefresh(ventureId);
  const registryQuery = useQuery({ queryKey: ["experiments", ventureId], queryFn: () => listExperiments(ventureId) });
  const done = () => {
    registryQuery.refetch();
    refresh();
  };
  const importOne = useMutation({ mutationFn: (id?: string) => importPlanExperiments(ventureId, id ? [id] : undefined), onSuccess: done });
  const [title, setTitle] = useState("");
  const create = useMutation({
    mutationFn: () => createExperiment(ventureId, { title: title.trim() }),
    onSuccess: () => {
      setTitle("");
      done();
    },
  });
  const experiments = registryQuery.data?.experiments ?? [];
  const summary = registryQuery.data?.summary;
  const imported = new Set(experiments.filter((e) => e.source === "ai_plan").map((e) => e.source_ref));
  const notImported = planExperiments.filter((p) => !imported.has(p.id));

  return (
    <section aria-labelledby="registry-title" className="flex flex-col gap-3 rounded-lg border bg-white p-4" data-testid="experiment-registry">
      <h3 id="registry-title" className="flex items-center gap-2 font-semibold">
        <ClipboardCheck aria-hidden className="size-5" />
        {t("title")}
      </h3>
      <p className="text-muted-foreground text-sm">{t("intro")}</p>
      {legacyResultIds.length > 0 && (
        <p role="note" className="rounded-md border border-amber-300 bg-amber-50 p-2 text-xs text-amber-900" data-testid="legacy-unverified">
          {t("legacyUnverified", { count: legacyResultIds.length })}
        </p>
      )}
      {summary && (
        <p className="text-xs" data-testid="registry-summary">
          {t("summary", {
            total: summary.total,
            passed: summary.counts.passed,
            failed: summary.counts.failed,
            inconclusive: summary.counts.inconclusive,
            notRun: summary.counts.not_run,
            drafts: summary.drafts,
          })}
        </p>
      )}

      {notImported.length > 0 && (
        <div className="flex flex-col gap-1 rounded-md border bg-slate-50/60 p-2" data-testid="plan-to-register">
          <div className="flex items-center justify-between gap-2">
            <p className="text-xs font-semibold">{t("fromPlan")}</p>
            <Button size="sm" variant="outline" disabled={importOne.isPending} onClick={() => importOne.mutate(undefined)}>
              {t("importAll")}
            </Button>
          </div>
          <ul className="flex flex-col gap-1 text-xs">
            {notImported.map((p) => (
              <li key={p.id} className="flex items-center justify-between gap-2">
                <span>{p.title}</span>
                <Button size="sm" variant="ghost" disabled={importOne.isPending} onClick={() => importOne.mutate(p.id)}>
                  {t("import")}
                </Button>
              </li>
            ))}
          </ul>
        </div>
      )}

      <form
        className="flex flex-wrap items-end gap-2"
        onSubmit={(e) => {
          e.preventDefault();
          if (title.trim()) create.mutate();
        }}
      >
        <label className="flex min-w-48 flex-1 flex-col gap-1 text-xs font-medium">
          {t("newTitle")}
          <Input className="h-8" value={title} maxLength={300} onChange={(e) => setTitle(e.target.value)} />
        </label>
        <Button type="submit" size="sm" disabled={!title.trim() || create.isPending}>
          <Plus aria-hidden className="size-4" />
          {t("add")}
        </Button>
      </form>

      {experiments.length === 0 ? (
        <p className="text-muted-foreground text-sm">{t("none")}</p>
      ) : (
        <ul className="flex flex-col gap-2">
          {experiments.map((experiment) => (
            <ExperimentItem key={experiment.id} ventureId={ventureId} experiment={experiment} onChanged={done} />
          ))}
        </ul>
      )}
    </section>
  );
}

function protocolOf(e: RegisteredExperiment): ExperimentProtocol {
  const c = e.current;
  return {
    assumption_tested: c.assumption_tested,
    method_type: c.method_type,
    method: c.method,
    participants: c.participants,
    sample_size: c.sample_size,
    metric: c.metric,
    unit: c.unit,
    comparator: c.comparator,
    pass_threshold: c.pass_threshold,
    fail_threshold: c.fail_threshold,
    critical: c.critical,
    duration_weeks: c.duration_weeks,
    budget: c.budget,
    stop_rule: c.stop_rule,
  };
}

function ExperimentItem({ ventureId, experiment, onChanged }: { ventureId: string; experiment: RegisteredExperiment; onChanged: () => void }) {
  const t = useTranslations("Experiments");
  const [editing, setEditing] = useState(false);
  const [protocol, setProtocol] = useState<ExperimentProtocol>(() => protocolOf(experiment));
  const [reason, setReason] = useState("");
  const [evidenceId, setEvidenceId] = useState("");
  const [value, setValue] = useState("");
  const [sampleN, setSampleN] = useState("");
  const evidenceQuery = useQuery({ queryKey: ["evidence", ventureId], queryFn: () => listEvidence(ventureId) });
  const move = useMutation({ mutationFn: (to: ExperimentState) => transitionExperiment(ventureId, experiment.id, to), onSuccess: onChanged });
  const amend = useMutation({
    mutationFn: () => amendExperiment(ventureId, experiment.id, { ...protocol, amendment_reason: reason.trim() }),
    onSuccess: () => {
      setEditing(false);
      setReason("");
      onChanged();
    },
  });
  const observe = useMutation({
    mutationFn: () =>
      recordObservation(ventureId, experiment.id, { evidence_id: evidenceId, value: Number(value), sample_n: Number(sampleN) }),
    onSuccess: () => {
      setValue("");
      setSampleN("");
      onChanged();
    },
  });
  const set = (patch: Partial<ExperimentProtocol>) => setProtocol((prev) => ({ ...prev, ...patch }));
  const refused = move.error instanceof RefusedError ? move.error.reasons : [];
  const registered = experiment.state !== "draft";
  const canObserve = experiment.state === "registered" || experiment.state === "running";
  const evidence = (evidenceQuery.data ?? []).filter((e) => e.review_state !== "withdrawn");
  const num = (v: string) => (v === "" ? null : Number(v));

  return (
    <li className="flex flex-col gap-2 rounded-md border p-3 text-sm" data-testid="experiment-item">
      <div className="flex flex-wrap items-center gap-2">
        <span className="font-mono text-xs font-semibold">{experiment.key}</span>
        <strong>{experiment.title}</strong>
        <span className="rounded-full border px-2 py-0.5 text-xs">{t(`states.${experiment.state}`)}</span>
        <span className={`rounded-full border px-2 py-0.5 text-xs font-medium ${OUTCOME_STYLE[experiment.outcome]}`} data-testid="experiment-outcome">
          {t(`outcomes.${experiment.outcome}`)}
          {experiment.outcome_reason === "insufficient_sample" && ` · ${t("insufficientSample")}`}
        </span>
        {experiment.current.critical && <span className="text-xs font-semibold text-red-800">{t("critical")}</span>}
        <span className="text-muted-foreground text-xs">{t("versionN", { n: experiment.current.version_no })}</span>
      </div>
      <p className="text-xs">
        {experiment.current.metric || t("noMetric")} {experiment.current.comparator === "at_least" ? "≥" : "≤"}{" "}
        {experiment.current.pass_threshold ?? "?"} {experiment.current.unit} · {t("sampleOf", { n: experiment.current.sample_size ?? "?" })}
      </p>
      {experiment.registration_gaps.length > 0 && experiment.state === "draft" && (
        <p className="text-xs text-amber-800">{t("gaps", { fields: experiment.registration_gaps.map((g) => t(`fields.${g}`)).join(", ") })}</p>
      )}

      <div className="flex flex-wrap items-center gap-2">
        {(["registered", "running", "completed", "cancelled"] as ExperimentState[])
          .filter((to) => experiment.allowed_transitions.includes(to) || (to === "registered" && experiment.state === "draft") || (to === "completed" && experiment.state === "running"))
          .map((to) => (
            <Button key={to} size="sm" variant="outline" disabled={move.isPending} onClick={() => move.mutate(to)}>
              {t(`moveTo.${to}`)}
            </Button>
          ))}
        {experiment.state !== "completed" && experiment.state !== "cancelled" && (
          <Button size="sm" variant="ghost" onClick={() => setEditing((v) => !v)}>
            {registered ? t("amend") : t("editProtocol")}
          </Button>
        )}
      </div>
      {refused.length > 0 && (
        <ul role="alert" className="list-disc pl-5 text-xs text-red-800" data-testid="experiment-refused">
          {refused.map((code) => (
            <li key={code}>
              {code.startsWith("missing:") ? t("missing", { field: t(`fields.${code.slice(8)}`) }) : t.has(`reasons.${code}`) ? t(`reasons.${code}`) : code}
            </li>
          ))}
        </ul>
      )}

      {editing && (
        <form
          className="grid gap-2 rounded-md bg-slate-50 p-2 sm:grid-cols-3"
          onSubmit={(e) => {
            e.preventDefault();
            amend.mutate();
          }}
          data-testid="amend-form"
        >
          <label className="flex flex-col gap-1 text-xs font-medium sm:col-span-3">
            {t("fields.metric")}
            <Input className="h-8" value={protocol.metric} onChange={(e) => set({ metric: e.target.value })} />
          </label>
          <label className="flex flex-col gap-1 text-xs font-medium">
            {t("fields.pass_threshold")}
            <Input className="h-8" type="number" value={protocol.pass_threshold ?? ""} onChange={(e) => set({ pass_threshold: num(e.target.value) })} />
          </label>
          <label className="flex flex-col gap-1 text-xs font-medium">
            {t("fields.fail_threshold")}
            <Input className="h-8" type="number" value={protocol.fail_threshold ?? ""} onChange={(e) => set({ fail_threshold: num(e.target.value) })} />
          </label>
          <label className="flex flex-col gap-1 text-xs font-medium">
            {t("fields.sample_size")}
            <Input className="h-8" type="number" min={1} value={protocol.sample_size ?? ""} onChange={(e) => set({ sample_size: num(e.target.value) })} />
          </label>
          <label className="flex flex-col gap-1 text-xs font-medium sm:col-span-2">
            {t("fields.stop_rule")}
            <Input className="h-8" value={protocol.stop_rule} maxLength={500} onChange={(e) => set({ stop_rule: e.target.value })} />
          </label>
          <label className="flex items-center gap-2 text-xs font-medium">
            <input type="checkbox" checked={protocol.critical} onChange={(e) => set({ critical: e.target.checked })} />
            {t("critical")}
          </label>
          <label className="flex flex-col gap-1 text-xs font-medium sm:col-span-3">
            {registered ? t("amendmentReason") : t("changeNote")}
            <Input className="h-8" value={reason} maxLength={500} onChange={(e) => setReason(e.target.value)} />
          </label>
          {registered && <p className="text-muted-foreground text-xs sm:col-span-3">{t("amendNote")}</p>}
          <Button type="submit" size="sm" className="self-start" disabled={!reason.trim() || amend.isPending}>
            {t("saveVersion")}
          </Button>
        </form>
      )}

      {canObserve && (
        <form
          className="flex flex-wrap items-end gap-2 rounded-md border border-sky-200 bg-sky-50 p-2"
          onSubmit={(e) => {
            e.preventDefault();
            if (evidenceId && value !== "" && sampleN !== "") observe.mutate();
          }}
          data-testid="observation-form"
        >
          <label className="flex min-w-48 flex-1 flex-col gap-1 text-xs font-medium">
            {t("observationEvidence")}
            <select className="border-input h-8 rounded-md border bg-white px-2 text-sm" value={evidenceId} onChange={(e) => setEvidenceId(e.target.value)}>
              <option value="">{t("chooseEvidence")}</option>
              {evidence.map((e) => (
                <option key={e.id} value={e.id}>
                  {e.qualifies ? "✓ " : "✗ "}
                  {e.statement.slice(0, 70)}
                </option>
              ))}
            </select>
          </label>
          <label className="flex flex-col gap-1 text-xs font-medium">
            {t("value")}
            <Input className="h-8 w-24" type="number" value={value} onChange={(e) => setValue(e.target.value)} />
          </label>
          <label className="flex flex-col gap-1 text-xs font-medium">
            {t("sampleN")}
            <Input className="h-8 w-20" type="number" min={0} value={sampleN} onChange={(e) => setSampleN(e.target.value)} />
          </label>
          <Button type="submit" size="sm" variant="outline" disabled={!evidenceId || value === "" || sampleN === "" || observe.isPending}>
            {t("record")}
          </Button>
          <p className="w-full text-xs text-sky-900">{t("observationRule")}</p>
        </form>
      )}

      {experiment.observations.length > 0 && (
        <ul className="flex flex-col gap-0.5 border-l-2 pl-2 text-xs">
          {experiment.observations.map((o) => (
            <li key={o.id} className={o.counts ? "" : "text-muted-foreground line-through"}>
              {t("observationLine", { version: o.version_no, value: o.value, n: o.sample_n })}{" "}
              {!o.counts && `(${t("notCounted")})`}
            </li>
          ))}
        </ul>
      )}
      {experiment.versions.length > 1 && (
        <details className="text-xs">
          <summary className="cursor-pointer">{t("history")}</summary>
          <ul className="mt-1 flex flex-col gap-0.5 pl-4">
            {experiment.versions.map((v) => (
              <li key={v.id}>
                v{v.version_no}: {v.metric} {v.comparator === "at_least" ? "≥" : "≤"} {v.pass_threshold ?? "?"}
                {v.amendment_reason && ` — ${v.amendment_reason}`}
              </li>
            ))}
          </ul>
        </details>
      )}
      {(amend.isError || observe.isError) && (
        <p role="alert" className="text-xs text-red-800">
          {t("saveFailed")}
        </p>
      )}
    </li>
  );
}
