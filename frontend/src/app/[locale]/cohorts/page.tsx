"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Plus, Users } from "lucide-react";
import { useTranslations } from "next-intl";
import { useState } from "react";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { RefusedError } from "@/lib/evidence-api";
import { addCohortMember, createCohort, listCohorts, removeCohortMember, type Cohort, type CohortRole } from "@/lib/cohort-api";
import { isAdmin, useSession } from "@/lib/session";

/** Program administrators create cohorts and assign faculty and students (SRS E11-01). */
export default function CohortsPage() {
  const t = useTranslations("Cohorts");
  const queryClient = useQueryClient();
  const session = useSession().data;
  const admin = isAdmin(session);
  const cohortsQuery = useQuery({ queryKey: ["cohorts"], queryFn: listCohorts });
  const [name, setName] = useState("");
  const [term, setTerm] = useState("");
  const create = useMutation({
    mutationFn: () => createCohort(name.trim(), term.trim()),
    onSuccess: () => {
      setName("");
      setTerm("");
      queryClient.invalidateQueries({ queryKey: ["cohorts"] });
    },
  });
  const cohorts = cohortsQuery.data ?? [];

  return (
    <main className="mx-auto flex max-w-4xl flex-col gap-4 p-4 sm:p-6">
      <h1 className="flex items-center gap-2 text-2xl font-bold">
        <Users aria-hidden className="size-6" />
        {t("title")}
      </h1>
      <p className="text-muted-foreground text-sm">{admin ? t("introAdmin") : t("introMember")}</p>
      {admin && (
        <form
          className="flex flex-wrap items-end gap-2 rounded-md border p-3"
          onSubmit={(e) => {
            e.preventDefault();
            if (name.trim()) create.mutate();
          }}
        >
          <label className="flex min-w-48 flex-1 flex-col gap-1 text-xs font-medium">
            {t("name")}
            <Input className="h-8" value={name} maxLength={200} onChange={(e) => setName(e.target.value)} />
          </label>
          <label className="flex flex-col gap-1 text-xs font-medium">
            {t("term")}
            <Input className="h-8 w-40" value={term} maxLength={100} onChange={(e) => setTerm(e.target.value)} />
          </label>
          <Button type="submit" size="sm" disabled={!name.trim() || create.isPending}>
            <Plus aria-hidden className="size-4" />
            {t("create")}
          </Button>
        </form>
      )}
      {cohortsQuery.isError && (
        <p role="alert" className="text-sm text-red-800">
          {t("loadFailed")}
        </p>
      )}
      {cohorts.length === 0 && cohortsQuery.isSuccess ? (
        <p className="text-muted-foreground text-sm">{t("none")}</p>
      ) : (
        <ul className="flex flex-col gap-3">
          {cohorts.map((cohort) => (
            <CohortCard key={cohort.id} cohort={cohort} admin={admin} />
          ))}
        </ul>
      )}
    </main>
  );
}

function CohortCard({ cohort, admin }: { cohort: Cohort; admin: boolean }) {
  const t = useTranslations("Cohorts");
  const queryClient = useQueryClient();
  const [email, setEmail] = useState("");
  const [role, setRole] = useState<CohortRole>("student");
  const refresh = () => queryClient.invalidateQueries({ queryKey: ["cohorts"] });
  const add = useMutation({
    mutationFn: () => addCohortMember(cohort.id, email.trim(), role),
    onSuccess: () => {
      setEmail("");
      refresh();
    },
  });
  const remove = useMutation({ mutationFn: (userId: string) => removeCohortMember(cohort.id, userId), onSuccess: refresh });
  const addError =
    add.error instanceof RefusedError
      ? add.error.detail === "not_an_organization_member"
        ? t("notMember")
        : add.error.detail === "already_in_cohort"
          ? t("alreadyIn")
          : t("saveFailed")
      : null;

  return (
    <li className="flex flex-col gap-2 rounded-md border p-3" data-testid="cohort-card">
      <div className="flex flex-wrap items-center gap-2">
        <strong>{cohort.name}</strong>
        {cohort.term && <span className="text-muted-foreground text-sm">{cohort.term}</span>}
        {cohort.my_role && <span className="rounded-full border px-2 py-0.5 text-xs">{t(`roles.${cohort.my_role}`)}</span>}
      </div>
      {cohort.members.length > 0 && (
        <ul className="flex flex-col gap-1 text-sm">
          {cohort.members.map((m) => (
            <li key={m.user_id} className="flex items-center gap-2">
              <span>{m.display_name || m.email}</span>
              <span className="text-muted-foreground text-xs">{t(`roles.${m.role}`)}</span>
              {admin && (
                <Button size="sm" variant="ghost" disabled={remove.isPending} onClick={() => remove.mutate(m.user_id)}>
                  {t("remove")}
                </Button>
              )}
            </li>
          ))}
        </ul>
      )}
      {admin && (
        <form
          className="flex flex-wrap items-end gap-2"
          onSubmit={(e) => {
            e.preventDefault();
            if (email.trim()) add.mutate();
          }}
        >
          <label className="flex min-w-48 flex-1 flex-col gap-1 text-xs font-medium">
            {t("memberEmail")}
            <Input className="h-8" type="email" value={email} onChange={(e) => setEmail(e.target.value)} />
          </label>
          <label className="flex flex-col gap-1 text-xs font-medium">
            {t("role")}
            <select className="border-input h-8 rounded-md border bg-white px-2 text-sm" value={role}
              onChange={(e) => setRole(e.target.value as CohortRole)}>
              <option value="student">{t("roles.student")}</option>
              <option value="faculty">{t("roles.faculty")}</option>
            </select>
          </label>
          <Button type="submit" size="sm" variant="outline" disabled={!email.trim() || add.isPending}>
            {t("addMember")}
          </Button>
          {addError && (
            <span role="alert" className="w-full text-xs text-red-800">
              {addError}
            </span>
          )}
        </form>
      )}
    </li>
  );
}
