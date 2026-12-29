"use client";

import { useMutation, useQuery } from "@tanstack/react-query";
import { Scale } from "lucide-react";
import { useTranslations } from "next-intl";
import { useState } from "react";

import { useValidationRefresh } from "@/components/validation-panels";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import {
  getDfvRubric,
  importAiDfv,
  listEvidence,
  rateDfvCriterion,
  type DfvCriterionStatus,
  type DfvRating,
  type DfvRubricResult,
} from "@/lib/evidence-api";

const STATUS_STYLE: Record<DfvCriterionStatus, string> = {
  supported: "text-green-800",
  unsupported: "text-amber-800",
  stale: "text-red-800",
  unknown: "text-muted-foreground",
};

/**
 * Stage 9: the versioned, evidence-linked DFV rubric (SRS E07). The score
 * is a rubric score, never a probability; evidence coverage is shown
 * separately, and a rating with no real evidence stays "unsupported".
 */
export function DfvRubricPanel({ ventureId, hasAiAssessment }: { ventureId: string; hasAiAssessment: boolean }) {
  const t = useTranslations("DfvRubric");
  const refresh = useValidationRefresh(ventureId);
  const rubricQuery = useQuery({ queryKey: ["dfv-rubric", ventureId], queryFn: () => getDfvRubric(ventureId) });
  const done = () => {
    rubricQuery.refetch();
    refresh();
  };
  const importAi = useMutation({ mutationFn: () => importAiDfv(ventureId), onSuccess: done });
  const result = rubricQuery.data;

  return (
    <section aria-labelledby="dfv-rubric-title" className="flex flex-col gap-3 rounded-lg border bg-white p-4" data-testid="dfv-rubric">
      <h3 id="dfv-rubric-title" className="flex items-center gap-2 font-semibold">
        <Scale aria-hidden className="size-5" />
        {t("title")}
      </h3>
      <p className="text-muted-foreground text-sm">{t("intro")}</p>
      {result && <Scores result={result} />}
      {result && !result.assessed && hasAiAssessment && (
        <Button size="sm" variant="outline" className="self-start" disabled={importAi.isPending} onClick={() => importAi.mutate()}>
          {t("importAi")}
        </Button>
      )}
      {result && (
        <table className="w-full table-fixed text-xs" data-testid="dfv-criteria">
          <colgroup>
            <col />
            <col className="w-24" />
            <col className="w-20" />
            <col className="w-28" />
            <col className="w-20" />
          </colgroup>
          <thead>
            <tr className="text-left">
              <th scope="col" className="p-1">{t("criterion")}</th>
              <th scope="col" className="p-1">{t("rating")}</th>
              <th scope="col" className="p-1">{t("assessor")}</th>
              <th scope="col" className="p-1">{t("support")}</th>
              <th scope="col" className="p-1">
                <span className="sr-only">{t("rerate")}</span>
              </th>
            </tr>
          </thead>
          <tbody>
            {result.criteria.map((c) => (
              <CriterionRow key={c.criterion} ventureId={ventureId} criterion={c} onSaved={done} />
            ))}
          </tbody>
        </table>
      )}
      {result && result.history.length > 0 && (
        <details className="text-xs">
          <summary className="cursor-pointer">{t("history")}</summary>
          <ul className="mt-1 flex flex-col gap-0.5 pl-4">
            {result.history.map((h) => (
              <li key={h.id}>
                {t(`criteria.${h.criterion}`)}: {t(`ratings.${h.rating}`)} ({t(`assessors.${h.assessor_kind}`)})
                {h.reason && ` — ${h.reason}`}
              </li>
            ))}
          </ul>
        </details>
      )}
    </section>
  );
}

function Scores({ result }: { result: DfvRubricResult }) {
  const t = useTranslations("DfvRubric");
  const show = (v: number | null) => (v === null ? t("notAssessed") : String(v));
  return (
    <div className="flex flex-col gap-1" data-testid="dfv-scores">
      <div className="grid grid-cols-2 gap-2 sm:grid-cols-5">
        {(["desirability", "feasibility", "viability"] as const).map((d) => (
          <div key={d} className="rounded-md border p-2">
            <p className="text-muted-foreground text-xs">{t(`dimensions.${d}`)}</p>
            <p className="font-bold tabular-nums">{show(result.dimensions[d] ?? null)}</p>
          </div>
        ))}
        <div className="rounded-md border p-2" data-testid="dfv-overall">
          <p className="text-muted-foreground text-xs">{t("overall")}</p>
          <p className="font-bold tabular-nums">{show(result.overall)}</p>
        </div>
        <div className="rounded-md border p-2" data-testid="dfv-coverage">
          <p className="text-muted-foreground text-xs">{t("coverage")}</p>
          <p className="font-bold tabular-nums">
            {result.coverage.supported} / {result.coverage.total}
          </p>
        </div>
      </div>
      <p className="text-muted-foreground text-xs">
        {t("notProbability")} {result.unknown > 0 && t("unknownExcluded", { n: result.unknown })}
      </p>
    </div>
  );
}

function CriterionRow({
  ventureId,
  criterion,
  onSaved,
}: {
  ventureId: string;
  criterion: DfvRubricResult["criteria"][number];
  onSaved: () => void;
}) {
  const t = useTranslations("DfvRubric");
  const [open, setOpen] = useState(false);
  const [rating, setRating] = useState<DfvRating>(criterion.rating);
  const [reason, setReason] = useState("");
  const [evidenceIds, setEvidenceIds] = useState<string[]>(criterion.evidence_ids);
  const evidenceQuery = useQuery({ queryKey: ["evidence", ventureId], queryFn: () => listEvidence(ventureId), enabled: open });
  const save = useMutation({
    mutationFn: () => rateDfvCriterion(ventureId, { criterion: criterion.criterion, rating, reason: reason.trim(), evidence_ids: evidenceIds }),
    onSuccess: () => {
      setOpen(false);
      setReason("");
      onSaved();
    },
  });
  return (
    <>
      <tr className="border-t" data-testid={`criterion-${criterion.criterion}`}>
        <td className="p-1">{t(`criteria.${criterion.criterion}`)}</td>
        <td className="p-1">{t(`ratings.${criterion.rating}`)}</td>
        <td className="p-1">{criterion.assessor_kind ? t(`assessors.${criterion.assessor_kind}`) : "—"}</td>
        <td className={`p-1 font-medium ${STATUS_STYLE[criterion.status]}`}>{t(`statuses.${criterion.status}`)}</td>
        <td className="p-1">
          <Button size="sm" variant="ghost" onClick={() => setOpen((v) => !v)}>
            {t("rerate")}
          </Button>
        </td>
      </tr>
      {open && (
        <tr>
          <td colSpan={5} className="p-1">
            <form
              className="flex flex-col gap-2 rounded-md bg-slate-50 p-2"
              onSubmit={(e) => {
                e.preventDefault();
                if (reason.trim()) save.mutate();
              }}
            >
              <div className="flex flex-wrap items-end gap-2">
                <label className="flex flex-col gap-1 text-xs font-medium">
                  {t("rating")}
                  <select
                    className="border-input h-8 rounded-md border bg-white px-2 text-sm"
                    value={rating}
                    onChange={(e) => setRating(e.target.value as DfvRating)}
                  >
                    {(["strong", "moderate", "weak", "unknown"] as DfvRating[]).map((r) => (
                      <option key={r} value={r}>
                        {t(`ratings.${r}`)}
                      </option>
                    ))}
                  </select>
                </label>
                <label className="flex min-w-48 flex-1 flex-col gap-1 text-xs font-medium">
                  {t("reason")}
                  <Input className="h-8" value={reason} maxLength={1000} onChange={(e) => setReason(e.target.value)} />
                </label>
              </div>
              <fieldset className="flex flex-col gap-1 text-xs">
                <legend className="font-medium">{t("evidence")}</legend>
                {(evidenceQuery.data ?? [])
                  .filter((e) => e.review_state !== "withdrawn")
                  .map((e) => (
                    <label key={e.id} className="flex items-start gap-2">
                      <input
                        type="checkbox"
                        checked={evidenceIds.includes(e.id)}
                        onChange={(ev) =>
                          setEvidenceIds(ev.target.checked ? [...evidenceIds, e.id] : evidenceIds.filter((i) => i !== e.id))
                        }
                      />
                      <span>
                        {e.qualifies ? "✓ " : "✗ "}
                        {e.statement.slice(0, 120)}
                      </span>
                    </label>
                  ))}
              </fieldset>
              <Button type="submit" size="sm" className="self-start" disabled={!reason.trim() || save.isPending}>
                {t("saveRating")}
              </Button>
              {save.isError && (
                <p role="alert" className="text-xs text-red-800">
                  {t("saveFailed")}
                </p>
              )}
            </form>
          </td>
        </tr>
      )}
    </>
  );
}
