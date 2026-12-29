"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { AlertTriangle, CheckCircle2, Circle, Lock, Plus, ShieldAlert, UserRound } from "lucide-react";
import { useTranslations } from "next-intl";
import { useState } from "react";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import {
  RISK_CATEGORIES,
  RISK_LENSES,
  RISK_STATUSES,
  SEVERITIES,
  createRespondent,
  createRisk,
  getGates,
  listRespondents,
  listRisks,
  recordConsent,
  updateRespondent,
  updateRisk,
  withdrawConsent,
  type Eligibility,
  type Gate,
  type GateState,
  type Respondent,
  type Risk,
  type RiskFields,
} from "@/lib/evidence-api";

const SELECT = "border-input h-8 rounded-md border bg-white px-2 text-sm";
const GATE_STYLE: Record<GateState, string> = {
  passed: "border-green-300 bg-green-50 text-green-900",
  not_ready: "border-slate-300 bg-white text-slate-700",
  blocked: "border-red-300 bg-red-50 text-red-900",
};

/** Invalidate everything a change to evidence, risks or consent can affect. */
export function useValidationRefresh(ventureId: string) {
  const queryClient = useQueryClient();
  return () => {
    for (const key of ["evidence", "hypotheses", "decision-dossier", "gates", "risks", "respondents", "experiments", "dfv-rubric"]) {
      queryClient.invalidateQueries({ queryKey: [key, ventureId] });
    }
  };
}

/** Turns a failed-predicate code into words, e.g. "gate_not_passed:G2". */
export function gateReason(t: ReturnType<typeof useTranslations<"Gates">>, code: string): string {
  if (code.startsWith("gate_not_passed:")) return t("reasons.gate_not_passed", { gate: code.split(":")[1] });
  return t.has(`reasons.${code}`) ? t(`reasons.${code}`) : code;
}

function GateIcon({ state }: { state: GateState }) {
  if (state === "passed") return <CheckCircle2 aria-hidden className="size-4" />;
  if (state === "blocked") return <Lock aria-hidden className="size-4" />;
  return <Circle aria-hidden className="size-4" />;
}

export function GateBadges({ gates }: { gates: Gate[] }) {
  const t = useTranslations("Gates");
  return (
    <ul className="flex flex-wrap gap-1.5" data-testid="gate-badges">
      {gates.map((gate) => (
        <li key={gate.id}>
          <span
            className={`inline-flex items-center gap-1 rounded-full border px-2 py-0.5 text-xs font-medium ${GATE_STYLE[gate.state]}`}
            data-testid={`gate-${gate.id}`}
            title={gate.failed.map((code) => gateReason(t, code)).join(" ")}
          >
            <GateIcon state={gate.state} />
            {gate.id} · {t(`states.${gate.state}`)}
          </span>
        </li>
      ))}
    </ul>
  );
}

/** G1-G6 with what each still needs (SRS E04). */
export function GatesStrip({ ventureId }: { ventureId: string }) {
  const t = useTranslations("Gates");
  const gatesQuery = useQuery({ queryKey: ["gates", ventureId], queryFn: () => getGates(ventureId) });
  const result = gatesQuery.data;
  // Render nothing for a missing or malformed response rather than break the page.
  if (!result || !Array.isArray(result.gates)) return null;
  return (
    <section aria-labelledby="gates-title" className="flex flex-col gap-2 rounded-md border bg-slate-50/60 p-3" data-testid="gates-strip">
      <h3 id="gates-title" className="font-semibold">
        {t("title")}
      </h3>
      <p className="text-muted-foreground text-xs">{t("intro", { version: result.policy_version })}</p>
      <GateBadges gates={result.gates} />
      <ul className="flex flex-col gap-1 text-xs">
        {result.gates.map((gate) => (
          <li key={gate.id}>
            <details>
              <summary className="cursor-pointer">
                <strong>{gate.id}</strong> {t(`names.${gate.key}`)} — {t(`states.${gate.state}`)}
              </summary>
              {gate.failed.length > 0 ? (
                <ul className="mt-1 list-disc pl-6 text-slate-700">
                  {gate.failed.map((code) => (
                    <li key={code}>{gateReason(t, code)}</li>
                  ))}
                </ul>
              ) : (
                <p className="mt-1 pl-6 text-green-800">{t("allMet")}</p>
              )}
            </details>
          </li>
        ))}
      </ul>
      <p className="text-muted-foreground text-[11px]">{t("facultyNotConfigured")}</p>
    </section>
  );
}

// --- Respondents and consent -----------------------------------------------------

export function RespondentsSection({ ventureId }: { ventureId: string }) {
  const t = useTranslations("Respondents");
  const refresh = useValidationRefresh(ventureId);
  const respondentsQuery = useQuery({ queryKey: ["respondents", ventureId], queryFn: () => listRespondents(ventureId) });
  const [segment, setSegment] = useState("");
  const [eligibility, setEligibility] = useState<Eligibility>("eligible");
  const add = useMutation({
    mutationFn: () => createRespondent(ventureId, { segment: segment.trim(), eligibility }),
    onSuccess: () => {
      setSegment("");
      refresh();
    },
  });
  const respondents = Array.isArray(respondentsQuery.data) ? respondentsQuery.data : [];
  return (
    <section aria-labelledby="respondents-title" className="flex flex-col gap-3" data-testid="respondents">
      <h3 id="respondents-title" className="flex items-center gap-2 font-semibold">
        <UserRound aria-hidden className="size-4" />
        {t("title")}
      </h3>
      <p role="note" className="rounded-md border border-amber-300 bg-amber-50 p-2 text-xs text-amber-900">
        {t("privacy")}
      </p>
      <form
        className="flex flex-wrap items-end gap-2"
        onSubmit={(e) => {
          e.preventDefault();
          add.mutate();
        }}
      >
        <label className="flex min-w-48 flex-1 flex-col gap-1 text-xs font-medium">
          {t("segment")}
          <Input className="h-8" value={segment} maxLength={200} onChange={(e) => setSegment(e.target.value)} />
        </label>
        <label className="flex flex-col gap-1 text-xs font-medium">
          {t("eligibility")}
          <select className={SELECT} value={eligibility} onChange={(e) => setEligibility(e.target.value as Eligibility)}>
            {(["eligible", "unknown", "ineligible"] as Eligibility[]).map((e) => (
              <option key={e} value={e}>
                {t(`eligibilityValues.${e}`)}
              </option>
            ))}
          </select>
        </label>
        <Button type="submit" size="sm" disabled={add.isPending}>
          <Plus aria-hidden className="size-4" />
          {t("add")}
        </Button>
      </form>
      {respondents.length === 0 ? (
        <p className="text-muted-foreground text-sm">{t("none")}</p>
      ) : (
        <ul className="flex flex-col gap-2">
          {respondents.map((respondent) => (
            <RespondentItem key={respondent.id} ventureId={ventureId} respondent={respondent} onChanged={refresh} />
          ))}
        </ul>
      )}
    </section>
  );
}

function RespondentItem({ ventureId, respondent, onChanged }: { ventureId: string; respondent: Respondent; onChanged: () => void }) {
  const t = useTranslations("Respondents");
  const [purpose, setPurpose] = useState("");
  const [instrument, setInstrument] = useState("");
  const [confirming, setConfirming] = useState<string | null>(null);
  const setEligibility = useMutation({
    mutationFn: (value: Eligibility) => updateRespondent(ventureId, respondent.id, { eligibility: value }),
    onSuccess: onChanged,
  });
  const consent = useMutation({
    mutationFn: () => recordConsent(ventureId, respondent.id, { purpose: purpose.trim(), instrument_version: instrument.trim() }),
    onSuccess: () => {
      setPurpose("");
      setInstrument("");
      onChanged();
    },
  });
  const withdraw = useMutation({
    mutationFn: (consentId: string) => withdrawConsent(ventureId, respondent.id, consentId),
    onSuccess: () => {
      setConfirming(null);
      onChanged();
    },
  });
  return (
    <li className="flex flex-col gap-2 rounded-md border p-3 text-sm" data-testid="respondent-item">
      <div className="flex flex-wrap items-center gap-2">
        <span className="font-mono text-xs font-semibold">{respondent.code}</span>
        {respondent.segment && <span className="text-muted-foreground text-xs">{respondent.segment}</span>}
        <label className="ml-auto flex items-center gap-1 text-xs">
          {t("eligibility")}
          <select
            className={SELECT}
            value={respondent.eligibility}
            disabled={setEligibility.isPending}
            onChange={(e) => setEligibility.mutate(e.target.value as Eligibility)}
          >
            {(["eligible", "unknown", "ineligible"] as Eligibility[]).map((e) => (
              <option key={e} value={e}>
                {t(`eligibilityValues.${e}`)}
              </option>
            ))}
          </select>
        </label>
      </div>
      {(respondent.consents ?? []).length > 0 && (
        <ul className="flex flex-col gap-1 text-xs">
          {respondent.consents.map((c) => (
            <li key={c.id} className="flex flex-wrap items-center gap-2" data-testid="consent-item">
              <span className={c.active ? "text-green-800" : "text-muted-foreground line-through"}>
                {c.active ? t("consentActive") : t("consentWithdrawn")}: {c.purpose}
                {c.instrument_version && ` (${c.instrument_version})`}
              </span>
              {c.active &&
                (confirming === c.id ? (
                  <span role="alertdialog" aria-label={t("confirmWithdrawTitle")} className="flex flex-wrap items-center gap-2 text-red-900">
                    {t("confirmWithdraw")}
                    <Button size="sm" variant="destructive" disabled={withdraw.isPending} onClick={() => withdraw.mutate(c.id)}>
                      {t("confirmWithdrawYes")}
                    </Button>
                    <Button size="sm" variant="ghost" onClick={() => setConfirming(null)}>
                      {t("cancel")}
                    </Button>
                  </span>
                ) : (
                  <Button size="sm" variant="ghost" onClick={() => setConfirming(c.id)}>
                    {t("withdraw")}
                  </Button>
                ))}
            </li>
          ))}
        </ul>
      )}
      <form
        className="flex flex-wrap items-end gap-2"
        onSubmit={(e) => {
          e.preventDefault();
          if (purpose.trim()) consent.mutate();
        }}
      >
        <label className="flex min-w-48 flex-1 flex-col gap-1 text-xs font-medium">
          {t("consentPurpose")}
          <Input className="h-8" value={purpose} maxLength={500} onChange={(e) => setPurpose(e.target.value)} />
        </label>
        <label className="flex flex-col gap-1 text-xs font-medium">
          {t("instrumentVersion")}
          <Input className="h-8 w-28" value={instrument} maxLength={100} onChange={(e) => setInstrument(e.target.value)} />
        </label>
        <Button type="submit" size="sm" variant="outline" disabled={!purpose.trim() || consent.isPending}>
          {t("recordConsent")}
        </Button>
      </form>
      {(setEligibility.isError || consent.isError || withdraw.isError) && (
        <p role="alert" className="text-xs text-red-800">
          {t("saveFailed")}
        </p>
      )}
    </li>
  );
}

// --- Risk register ---------------------------------------------------------------

const NEW_RISK: RiskFields = {
  title: "",
  description: "",
  stakeholder: "",
  lens: "people",
  category: "safety",
  severity: "high",
  residual_severity: "high",
  mitigation: "",
  owner: "",
  status: "open",
};

export function RiskRegister({ ventureId }: { ventureId: string }) {
  const t = useTranslations("Risks");
  const refresh = useValidationRefresh(ventureId);
  const risksQuery = useQuery({ queryKey: ["risks", ventureId], queryFn: () => listRisks(ventureId) });
  const risks = Array.isArray(risksQuery.data) ? risksQuery.data : [];
  return (
    <section aria-labelledby="risks-title" className="flex flex-col gap-3" data-testid="risk-register">
      <h3 id="risks-title" className="flex items-center gap-2 font-semibold">
        <ShieldAlert aria-hidden className="size-4" />
        {t("title")}
      </h3>
      <p className="text-muted-foreground text-xs">{t("rule")}</p>
      <RiskForm key="new" ventureId={ventureId} onSaved={refresh} />
      {risks.length === 0 ? (
        <p className="text-muted-foreground text-sm">{t("none")}</p>
      ) : (
        <ul className="flex flex-col gap-2">
          {risks.map((risk) => (
            <li
              key={risk.id}
              className={`flex flex-col gap-1 rounded-md border p-3 text-sm ${risk.blocking ? "border-red-300 bg-red-50" : ""}`}
              data-testid="risk-item"
            >
              <div className="flex flex-wrap items-center gap-2">
                <strong>{risk.title}</strong>
                <span className="text-xs">
                  {t(`lenses.${risk.lens}`)} · {t(`categories.${risk.category}`)} · {t("residual")}: {t(`severities.${risk.residual_severity}`)} ·{" "}
                  {t(`statuses.${risk.status}`)}
                </span>
                {risk.blocking && (
                  <span className="inline-flex items-center gap-1 text-xs font-semibold text-red-800" data-testid="risk-blocking">
                    <AlertTriangle aria-hidden className="size-3.5" />
                    {t("blocking")}
                  </span>
                )}
              </div>
              {risk.mitigation && <p className="text-xs">{t("mitigationLabel")}: {risk.mitigation}</p>}
              <details>
                <summary className="cursor-pointer text-xs">{t("edit")}</summary>
                <RiskForm ventureId={ventureId} risk={risk} onSaved={refresh} />
              </details>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

function RiskForm({ ventureId, risk, onSaved }: { ventureId: string; risk?: Risk; onSaved: () => void }) {
  const t = useTranslations("Risks");
  const [form, setForm] = useState<RiskFields>(() => (risk ? { ...risk } : { ...NEW_RISK }));
  const set = (patch: Partial<RiskFields>) => setForm((prev) => ({ ...prev, ...patch }));
  const save = useMutation({
    mutationFn: () =>
      risk
        ? updateRisk(ventureId, risk.id, { ...pick(form), expected_row_version: risk.row_version })
        : createRisk(ventureId, pick(form)),
    onSuccess: () => {
      if (!risk) setForm({ ...NEW_RISK });
      onSaved();
    },
  });
  const needsMitigation = (form.status === "mitigated" || form.status === "closed") && !form.mitigation.trim();
  const idPrefix = risk ? `risk-${risk.id}` : "risk-new";
  const select = (key: "lens" | "category" | "severity" | "residual_severity" | "status", values: readonly string[], group: string) => (
    <label className="flex flex-col gap-1 text-xs font-medium">
      {t(`fields.${key}`)}
      <select className={SELECT} value={form[key]} onChange={(e) => set({ [key]: e.target.value } as Partial<RiskFields>)}>
        {values.map((v) => (
          <option key={v} value={v}>
            {t(`${group}.${v}`)}
          </option>
        ))}
      </select>
    </label>
  );
  return (
    <form
      className="mt-1 flex flex-col gap-2 rounded-md border bg-slate-50/60 p-3"
      onSubmit={(e) => {
        e.preventDefault();
        if (form.title.trim() && !needsMitigation) save.mutate();
      }}
    >
      <label htmlFor={`${idPrefix}-title`} className="text-xs font-medium">
        {t("fields.title")}
      </label>
      <Input id={`${idPrefix}-title`} className="h-8" value={form.title} maxLength={200} onChange={(e) => set({ title: e.target.value })} />
      <div className="flex flex-wrap gap-2">
        {select("lens", RISK_LENSES, "lenses")}
        {select("category", RISK_CATEGORIES, "categories")}
        {select("severity", SEVERITIES, "severities")}
        {select("residual_severity", SEVERITIES, "severities")}
        {select("status", RISK_STATUSES, "statuses")}
      </div>
      <label htmlFor={`${idPrefix}-mitigation`} className="text-xs font-medium">
        {t("fields.mitigation")}
      </label>
      <Textarea id={`${idPrefix}-mitigation`} rows={2} value={form.mitigation} maxLength={4000} onChange={(e) => set({ mitigation: e.target.value })} />
      <div className="flex flex-wrap gap-2">
        <label className="flex min-w-40 flex-1 flex-col gap-1 text-xs font-medium">
          {t("fields.stakeholder")}
          <Input className="h-8" value={form.stakeholder} maxLength={200} onChange={(e) => set({ stakeholder: e.target.value })} />
        </label>
        <label className="flex min-w-40 flex-1 flex-col gap-1 text-xs font-medium">
          {t("fields.owner")}
          <Input className="h-8" value={form.owner} maxLength={100} onChange={(e) => set({ owner: e.target.value })} />
        </label>
      </div>
      {needsMitigation && <p className="text-xs text-amber-800">{t("mitigationRequired")}</p>}
      <div className="flex items-center gap-2">
        <Button type="submit" size="sm" disabled={!form.title.trim() || needsMitigation || save.isPending}>
          {risk ? t("save") : t("add")}
        </Button>
        {save.isError && (
          <span role="alert" className="text-xs text-red-800">
            {t("saveFailed")}
          </span>
        )}
      </div>
    </form>
  );
}

function pick(form: RiskFields): RiskFields {
  const { title, description, stakeholder, lens, category, severity, residual_severity, mitigation, owner, status } = form;
  return { title, description, stakeholder, lens, category, severity, residual_severity, mitigation, owner, status };
}
