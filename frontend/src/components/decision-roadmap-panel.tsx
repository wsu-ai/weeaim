"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { AlertTriangle, Lock, Plus, Trash2 } from "lucide-react";
import { useFormatter, useTranslations } from "next-intl";
import { useState } from "react";

import { OriginBadge } from "@/components/evidence-workspace";
import { GateBadges, gateReason } from "@/components/validation-panels";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import {
  DECISION_CHOICES,
  RefusedError,
  getDecisionDossier,
  listEvidence,
  saveDecision,
  type DecisionAnswers,
  type DecisionDossier,
  type RoadmapItem,
} from "@/lib/evidence-api";

const MIN_RATIONALE = 50;

function initialAnswers(saved: Record<string, unknown> | null): DecisionAnswers {
  const a = (saved ?? {}) as Partial<DecisionAnswers>;
  return {
    choice: a.choice ?? null,
    rationale: a.rationale ?? "",
    residual_risks: a.residual_risks ?? "",
    roadmap_items: a.roadmap_items ?? [],
    evidence_ids: a.evidence_ids ?? [],
  };
}

const NEW_ITEM: RoadmapItem = { task: "", owner: "", due: null, cost: null, success_criterion: "", depends_on: "" };

/**
 * Stage 15: the founder's own decision. The dossier and which choices are
 * available come from the server (app/wizard/decision.py); the AI never
 * makes or finalizes the decision.
 */
export function DecisionRoadmapPanel({
  ventureId,
  savedAnswers,
  status,
}: {
  ventureId: string;
  savedAnswers: Record<string, unknown> | null;
  status: string;
}) {
  const t = useTranslations("Decision");
  const tGates = useTranslations("Gates");
  const format = useFormatter();
  const queryClient = useQueryClient();
  // Gate codes ("gate_not_passed:G2") are explained by the Gates messages.
  const reasonText = (code: string) =>
    code.startsWith("gate_not_passed:") ? gateReason(tGates, code) : t.has(`reasons.${code}`) ? t(`reasons.${code}`) : code;
  const [answers, setAnswers] = useState<DecisionAnswers>(() => initialAnswers(savedAnswers));
  const dossierQuery = useQuery({ queryKey: ["decision-dossier", ventureId], queryFn: () => getDecisionDossier(ventureId) });
  const evidenceQuery = useQuery({ queryKey: ["evidence", ventureId], queryFn: () => listEvidence(ventureId) });

  const save = useMutation({
    mutationFn: (complete: boolean) => saveDecision(ventureId, answers, complete),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["stages", ventureId] });
      queryClient.invalidateQueries({ queryKey: ["decision-dossier", ventureId] });
    },
  });

  const dossier = dossierQuery.data;
  const decidedAt = (savedAnswers as Partial<DecisionAnswers> | null)?.decided_at;
  const savedHash = (savedAnswers as Partial<DecisionAnswers> | null)?.dossier_hash;
  const set = (patch: Partial<DecisionAnswers>) => setAnswers((prev) => ({ ...prev, ...patch }));
  const setItem = (index: number, patch: Partial<RoadmapItem>) =>
    set({ roadmap_items: answers.roadmap_items.map((item, i) => (i === index ? { ...item, ...patch } : item)) });
  const reasons = save.error instanceof RefusedError ? save.error.reasons : [];
  const evidence = (evidenceQuery.data ?? []).filter((e) => e.review_state !== "withdrawn");

  return (
    <section aria-labelledby="decision-title" className="flex flex-col gap-4 rounded-lg border bg-slate-50/60 p-4">
      <h3 id="decision-title" className="font-semibold">
        {t("title")}
      </h3>
      <p className="text-muted-foreground text-sm">{t("intro")}</p>

      {status === "completed" && decidedAt && (
        <p role="status" className="rounded-md border border-green-300 bg-green-50 p-2 text-sm text-green-900" data-testid="decision-submitted">
          {t("submitted", {
            date: format.dateTime(new Date(decidedAt), { dateStyle: "medium", timeStyle: "short" }),
            hash: (savedHash ?? "").slice(0, 12),
          })}
        </p>
      )}

      {dossierQuery.isError && (
        <p role="alert" className="text-sm text-red-800">
          {t("dossierFailed")}
        </p>
      )}
      {dossier && <DossierSummary dossier={dossier} />}

      <fieldset className="flex flex-col gap-2" data-testid="decision-choices">
        <legend className="mb-1 text-sm font-semibold">{t("choiceLegend")}</legend>
        {DECISION_CHOICES.map((choice) => {
          const option = dossier?.choices[choice];
          const unavailable = option ? !option.available : false;
          return (
            <label
              key={choice}
              className={`flex flex-col gap-0.5 rounded-md border bg-white p-2 text-sm ${unavailable ? "opacity-70" : ""}`}
            >
              <span className="flex items-center gap-2">
                <input
                  type="radio"
                  name="decision-choice"
                  value={choice}
                  checked={answers.choice === choice}
                  disabled={unavailable}
                  aria-labelledby={`choice-${choice}`}
                  aria-describedby={`choice-${choice}-hint${unavailable ? ` choice-${choice}-reasons` : ""}`}
                  onChange={() => set({ choice })}
                />
                <span id={`choice-${choice}`} className="font-medium">
                  {t(`choices.${choice}`)}
                </span>
                {unavailable && <Lock aria-hidden className="size-3.5" />}
              </span>
              <span id={`choice-${choice}-hint`} className="text-muted-foreground pl-6 text-xs">
                {t(`choiceHints.${choice}`)}
              </span>
              {unavailable && option && (
                <ul id={`choice-${choice}-reasons`} className="pl-6 text-xs text-amber-900" data-testid={`unavailable-${choice}`}>
                  {option.reasons.map((code) => (
                    <li key={code}>{reasonText(code)}</li>
                  ))}
                </ul>
              )}
            </label>
          );
        })}
      </fieldset>

      <div className="flex flex-col gap-1">
        <label htmlFor="decision-rationale" className="text-sm font-medium">
          {t("rationale")}
        </label>
        <Textarea id="decision-rationale" rows={4} value={answers.rationale} maxLength={4000}
          aria-describedby="decision-rationale-hint" onChange={(e) => set({ rationale: e.target.value })} />
        <span id="decision-rationale-hint" className="text-muted-foreground text-xs">
          {t("rationaleHint", { min: MIN_RATIONALE, count: answers.rationale.trim().length })}
        </span>
      </div>
      <div className="flex flex-col gap-1">
        <label htmlFor="decision-residual-risks" className="text-sm font-medium">
          {t("residualRisks")}
        </label>
        <Textarea id="decision-residual-risks" rows={2} value={answers.residual_risks} maxLength={4000}
          onChange={(e) => set({ residual_risks: e.target.value })} />
      </div>

      {evidence.length > 0 && (
        <fieldset className="flex flex-col gap-1">
          <legend className="mb-1 text-sm font-semibold">{t("evidenceLegend")}</legend>
          {evidence.map((record) => (
            <label key={record.id} className="flex items-start gap-2 text-xs">
              <input
                type="checkbox"
                className="mt-0.5"
                checked={answers.evidence_ids.includes(record.id)}
                onChange={(e) =>
                  set({
                    evidence_ids: e.target.checked
                      ? [...answers.evidence_ids, record.id]
                      : answers.evidence_ids.filter((id) => id !== record.id),
                  })
                }
              />
              <span>
                <OriginBadge evidence={record} /> {record.statement.slice(0, 160)}
              </span>
            </label>
          ))}
        </fieldset>
      )}

      <div className="flex flex-col gap-2" data-testid="roadmap">
        <h4 className="text-sm font-semibold">{t("roadmapTitle")}</h4>
        {answers.roadmap_items.map((item, index) => (
          <div key={item.id ?? index} className="grid gap-2 rounded-md border bg-white p-2 text-xs sm:grid-cols-6">
            <Input aria-label={t("roadmap.task")} placeholder={t("roadmap.task")} className="h-8 sm:col-span-2" value={item.task}
              onChange={(e) => setItem(index, { task: e.target.value })} />
            <Input aria-label={t("roadmap.owner")} placeholder={t("roadmap.owner")} className="h-8" value={item.owner}
              onChange={(e) => setItem(index, { owner: e.target.value })} />
            <Input aria-label={t("roadmap.due")} type="date" className="h-8" value={item.due ?? ""}
              onChange={(e) => setItem(index, { due: e.target.value || null })} />
            <Input aria-label={t("roadmap.cost")} placeholder={t("roadmap.cost")} type="number" min={0} className="h-8" value={item.cost ?? ""}
              onChange={(e) => setItem(index, { cost: e.target.value === "" ? null : Number(e.target.value) })} />
            <Button type="button" size="sm" variant="ghost" aria-label={t("roadmap.remove")}
              onClick={() => set({ roadmap_items: answers.roadmap_items.filter((_, i) => i !== index) })}>
              <Trash2 aria-hidden className="size-4" />
            </Button>
            <Input aria-label={t("roadmap.success")} placeholder={t("roadmap.success")} className="h-8 sm:col-span-6" value={item.success_criterion}
              onChange={(e) => setItem(index, { success_criterion: e.target.value })} />
          </div>
        ))}
        <Button type="button" size="sm" variant="outline" className="self-start"
          onClick={() => set({ roadmap_items: [...answers.roadmap_items, { ...NEW_ITEM }] })}>
          <Plus aria-hidden className="size-4" />
          {t("roadmap.add")}
        </Button>
      </div>

      <div className="flex flex-wrap items-center gap-3">
        <Button type="button" variant="outline" disabled={save.isPending} onClick={() => save.mutate(false)}>
          {t("saveDraft")}
        </Button>
        <Button type="button" disabled={save.isPending} onClick={() => save.mutate(true)}>
          {t("submit")}
        </Button>
        {save.isSuccess && !save.isPending && <span className="text-muted-foreground text-sm">{t("saved")}</span>}
      </div>
      {save.isError && (
        <div role="alert" className="text-sm text-red-800" data-testid="decision-error">
          {reasons.length > 0 ? (
            <ul className="list-disc pl-5">
              {reasons.map((code) => (
                <li key={code}>{reasonText(code)}</li>
              ))}
            </ul>
          ) : (
            t("saveFailed")
          )}
        </div>
      )}
    </section>
  );
}

function DossierSummary({ dossier }: { dossier: DecisionDossier }) {
  const t = useTranslations("Decision");
  const tEvidence = useTranslations("Evidence");
  const format = useFormatter();
  const completed = dossier.stages.filter((s) => s.status === "completed").length;
  const seed = dossier.finance?.metrics.seed_required;
  const currency = String(dossier.finance?.metrics.currency ?? "USD");
  const money = (value: number) => {
    try {
      return format.number(value, { style: "currency", currency, maximumFractionDigits: 0 });
    } catch {
      return format.number(value, { maximumFractionDigits: 0 });
    }
  };
  const tiles = [
    { key: "stages", label: t("dossier.stages"), value: `${completed} / ${dossier.stages.length}` },
    {
      key: "dfv",
      label: t("dossier.dfv"),
      // The evidence-linked rubric (E07) when assessed; else the AI's scores.
      value: dossier.dfv_rubric
        ? String(dossier.dfv_rubric.overall ?? "—")
        : dossier.dfv
          ? String(dossier.dfv.scores.overall ?? "—")
          : t("dossier.notAssessed"),
      detail: dossier.dfv_rubric
        ? t("dossier.rubricCoverage", { supported: dossier.dfv_rubric.coverage.supported, total: dossier.dfv_rubric.coverage.total })
        : dossier.dfv
          ? t("dossier.rubricNote")
          : undefined,
    },
    {
      key: "experiments",
      label: t("dossier.experiments"),
      value: t("dossier.experimentCounts", {
        passed: dossier.experiments.counts.passed,
        total: dossier.experiments.total,
      }),
      detail: t("dossier.notRun", { n: dossier.experiments.counts.not_run }),
    },
    {
      key: "evidence",
      label: t("dossier.evidence"),
      value: t("dossier.qualifyingOf", { qualifying: dossier.evidence.qualifying, total: dossier.evidence.total }),
      detail: Object.entries(dossier.evidence.by_origin_group)
        .map(([group, n]) => `${tEvidence(`groups.${group}`)} ${n}`)
        .join(" · "),
    },
    {
      key: "seed",
      label: t("dossier.seed"),
      value: typeof seed === "number" ? money(seed) : t("dossier.notAssessed"),
    },
  ];
  return (
    <div className="flex flex-col gap-2" data-testid="dossier">
      <div className="grid grid-cols-2 gap-2 sm:grid-cols-5">
        {tiles.map((tile) => (
          <div key={tile.key} className="rounded-md border bg-white p-2" data-testid={`dossier-${tile.key}`}>
            <p className="text-muted-foreground text-xs">{tile.label}</p>
            <p className="font-bold tabular-nums">{tile.value}</p>
            {tile.detail && <p className="text-muted-foreground text-[11px]">{tile.detail}</p>}
          </div>
        ))}
      </div>
      {dossier.warnings.length > 0 && (
        <ul role="alert" className="flex flex-col gap-1 rounded-md border border-amber-300 bg-amber-50 p-2 text-sm text-amber-900">
          {dossier.warnings.map((code) => (
            <li key={code} className="flex items-start gap-2">
              <AlertTriangle aria-hidden className="mt-0.5 size-4 shrink-0" />
              {t(`warnings.${code}`)}
            </li>
          ))}
        </ul>
      )}
      {dossier.gates && (
        <div className="flex flex-col gap-1" data-testid="dossier-gates">
          <p className="text-xs font-semibold">{t("dossier.gates", { version: dossier.gates.policy_version })}</p>
          <GateBadges gates={dossier.gates.gates} />
        </div>
      )}
      {dossier.risks && dossier.risks.blocking.length > 0 && (
        <div role="alert" className="rounded-md border border-red-300 bg-red-50 p-2 text-xs text-red-900" data-testid="dossier-risks">
          <p className="font-semibold">{t("blockingRisks")}</p>
          <ul className="list-disc pl-4">
            {dossier.risks.blocking.map((r) => (
              <li key={r.id}>{r.title}</li>
            ))}
          </ul>
        </div>
      )}
      {dossier.contradictions.length > 0 && (
        <div className="rounded-md border border-red-200 bg-red-50 p-2 text-xs text-red-900">
          <p className="font-semibold">{t("contradictions")}</p>
          <ul className="list-disc pl-4">
            {dossier.contradictions.map((c) => (
              <li key={`${c.hypothesis}-${c.evidence_id}`}>
                {c.hypothesis}: {c.statement}
              </li>
            ))}
          </ul>
        </div>
      )}
    </div>
  );
}
