"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Eye, MessageSquareText } from "lucide-react";
import { useFormatter, useTranslations } from "next-intl";
import { useState } from "react";

import { Button } from "@/components/ui/button";
import { Textarea } from "@/components/ui/textarea";
import { getMyAccess, giveFeedback, listCohorts, listFeedback, setVentureCohort } from "@/lib/cohort-api";

/** Read-only banner for cohort faculty (the server refuses their edits anyway). */
export function ReadOnlyBanner({ ventureId }: { ventureId: string }) {
  const t = useTranslations("Faculty");
  const accessQuery = useQuery({ queryKey: ["my-access", ventureId], queryFn: () => getMyAccess(ventureId) });
  if (!accessQuery.data?.read_only) return null;
  return (
    <p role="status" className="flex items-center gap-2 rounded-md border border-blue-300 bg-blue-50 p-2 text-sm text-blue-900" data-testid="read-only-banner">
      <Eye aria-hidden className="size-4" />
      {t("readOnly")}
    </p>
  );
}

/**
 * Faculty feedback on a venture (SRS E11-01): faculty of the venture's
 * cohort write it, the team reads it. Owners also choose the venture's cohort.
 */
export function FacultyPanel({ ventureId, stageSlug }: { ventureId: string; stageSlug: string | null }) {
  const t = useTranslations("Faculty");
  const format = useFormatter();
  const queryClient = useQueryClient();
  const accessQuery = useQuery({ queryKey: ["my-access", ventureId], queryFn: () => getMyAccess(ventureId) });
  const feedbackQuery = useQuery({ queryKey: ["feedback", ventureId], queryFn: () => listFeedback(ventureId) });
  const access = accessQuery.data;
  const cohortsQuery = useQuery({ queryKey: ["cohorts"], queryFn: listCohorts, enabled: !!access && !access.read_only });
  const [body, setBody] = useState("");
  const [forStage, setForStage] = useState(true);
  const send = useMutation({
    mutationFn: () => giveFeedback(ventureId, body.trim(), forStage ? stageSlug : null),
    onSuccess: (feedback) => {
      setBody("");
      queryClient.setQueryData(["feedback", ventureId], feedback);
    },
  });
  const choose = useMutation({
    mutationFn: (cohortId: string | null) => setVentureCohort(ventureId, cohortId),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["my-access", ventureId] }),
  });
  const feedback = Array.isArray(feedbackQuery.data) ? feedbackQuery.data : [];
  const cohorts = Array.isArray(cohortsQuery.data) ? cohortsQuery.data : [];
  const studyCohorts = cohorts.filter((c) => c.my_role === "student" || c.my_role === null);
  if (!access) return null;

  return (
    <section aria-labelledby="faculty-title" className="flex flex-col gap-3 rounded-lg border bg-white p-4" data-testid="faculty-panel">
      <h3 id="faculty-title" className="flex items-center gap-2 font-semibold">
        <MessageSquareText aria-hidden className="size-5" />
        {t("title")}
      </h3>
      {!access.read_only && studyCohorts.length > 0 && (
        <label className="flex flex-wrap items-center gap-2 text-sm">
          {t("cohort")}
          <select
            aria-label={t("cohort")}
            className="border-input h-8 rounded-md border bg-white px-2 text-sm"
            value={access.cohort_id ?? ""}
            disabled={choose.isPending}
            onChange={(e) => choose.mutate(e.target.value || null)}
          >
            <option value="">{t("noCohort")}</option>
            {studyCohorts.map((c) => (
              <option key={c.id} value={c.id}>
                {c.name}
                {c.term ? ` (${c.term})` : ""}
              </option>
            ))}
          </select>
          {choose.isError && (
            <span role="alert" className="text-xs text-red-800">
              {t("cohortFailed")}
            </span>
          )}
        </label>
      )}
      {feedback.length === 0 ? (
        <p className="text-muted-foreground text-sm">{t("none")}</p>
      ) : (
        <ul className="flex flex-col gap-2" data-testid="feedback-list">
          {feedback.map((f) => (
            <li key={f.id} className="rounded-md border bg-slate-50 p-2 text-sm">
              <p className="whitespace-pre-wrap">{f.body}</p>
              <p className="text-muted-foreground mt-1 text-xs">
                {[f.author, f.stage_slug ? t("onStage", { stage: f.stage_slug }) : null,
                  format.dateTime(new Date(f.created_at), { dateStyle: "medium", timeStyle: "short" })]
                  .filter(Boolean)
                  .join(" · ")}
              </p>
            </li>
          ))}
        </ul>
      )}
      {access.can_give_feedback && (
        <form
          className="flex flex-col gap-2"
          onSubmit={(e) => {
            e.preventDefault();
            if (body.trim()) send.mutate();
          }}
        >
          <label htmlFor="faculty-feedback" className="text-sm font-medium">
            {t("write")}
          </label>
          <Textarea id="faculty-feedback" rows={3} value={body} maxLength={4000} onChange={(e) => setBody(e.target.value)} />
          {stageSlug && (
            <label className="flex items-center gap-2 text-xs">
              <input type="checkbox" checked={forStage} onChange={(e) => setForStage(e.target.checked)} />
              {t("aboutThisStage")}
            </label>
          )}
          <Button type="submit" size="sm" className="self-start" disabled={!body.trim() || send.isPending}>
            {t("send")}
          </Button>
          {send.isError && (
            <p role="alert" className="text-xs text-red-800">
              {t("sendFailed")}
            </p>
          )}
        </form>
      )}
    </section>
  );
}
