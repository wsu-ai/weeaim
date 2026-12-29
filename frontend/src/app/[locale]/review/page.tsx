"use client";

import { useQuery } from "@tanstack/react-query";
import { ClipboardList } from "lucide-react";
import { useFormatter, useTranslations } from "next-intl";

import { Link } from "@/i18n/navigation";
import { getReviewQueue } from "@/lib/cohort-api";

/** Faculty review queue: ventures in the cohorts you teach, read-only (SRS E11-01). */
export default function ReviewPage() {
  const t = useTranslations("Review");
  const format = useFormatter();
  const queueQuery = useQuery({ queryKey: ["review-queue"], queryFn: getReviewQueue });
  const data = queueQuery.data;
  const when = (iso: string) => format.dateTime(new Date(iso), { dateStyle: "medium" });

  return (
    <main className="mx-auto flex max-w-4xl flex-col gap-4 p-4 sm:p-6">
      <h1 className="flex items-center gap-2 text-2xl font-bold">
        <ClipboardList aria-hidden className="size-6" />
        {t("title")}
      </h1>
      <p className="text-muted-foreground text-sm">{t("intro")}</p>
      {queueQuery.isError && (
        <p role="alert" className="text-sm text-red-800">
          {t("loadFailed")}
        </p>
      )}
      {data && data.cohorts.length === 0 && <p className="text-muted-foreground text-sm">{t("noCohorts")}</p>}
      {data && data.cohorts.length > 0 && data.items.length === 0 && (
        <p className="text-muted-foreground text-sm">{t("noVentures")}</p>
      )}
      {data && data.items.length > 0 && (
        <ul className="flex flex-col gap-2" data-testid="review-queue">
          {data.items.map((item) => (
            <li key={item.venture_id} className="flex flex-col gap-1 rounded-md border p-3 text-sm" data-testid="queue-item">
              <div className="flex flex-wrap items-center gap-2">
                <Link href={`/ventures/${item.venture_id}`} className="font-semibold text-blue-700 hover:underline">
                  {item.title}
                </Link>
                {item.decision_submitted && (
                  <span className="rounded-full border border-blue-300 bg-blue-50 px-2 py-0.5 text-xs text-blue-900">
                    {t("decisionSubmitted", { choice: item.decision_choice ?? "" })}
                  </span>
                )}
              </div>
              <p className="text-muted-foreground text-xs">
                {[
                  item.cohort,
                  item.owner,
                  t("progress", { done: item.completed_stages, total: item.total_stages }),
                  t("lastActivity", { date: when(item.last_activity) }),
                  item.last_feedback ? t("lastFeedback", { date: when(item.last_feedback) }) : t("noFeedbackYet"),
                ]
                  .filter(Boolean)
                  .join(" · ")}
              </p>
            </li>
          ))}
        </ul>
      )}
    </main>
  );
}
