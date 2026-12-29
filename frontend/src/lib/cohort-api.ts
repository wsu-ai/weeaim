// EEAIM v2.0 cohorts, faculty review queue and feedback (SRS E11-01).
// Access is enforced by the server (app/access.py); the UI only reflects it.

import { RefusedError } from "@/lib/evidence-api";

const API_URL = process.env.NEXT_PUBLIC_API_URL ?? "";

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const response = await fetch(`${API_URL}${path}`, {
    ...init,
    credentials: "include",
    headers: { "Content-Type": "application/json" },
  });
  if (!response.ok) {
    let detail: string | null = null;
    try {
      const body = await response.json();
      if (typeof body?.detail === "string") detail = body.detail;
    } catch {
      // Not JSON.
    }
    throw new RefusedError(`Request failed: ${response.status}`, response.status, detail, []);
  }
  return response.status === 204 ? (undefined as T) : response.json();
}

export type CohortRole = "faculty" | "student";
export type Cohort = {
  id: string;
  name: string;
  term: string;
  my_role: CohortRole | null;
  members: { user_id: string; email: string; display_name: string | null; role: CohortRole }[];
  created_at: string;
};

export const listCohorts = () => request<Cohort[]>("/api/cohorts");
export const createCohort = (name: string, term: string) =>
  request<Cohort>("/api/cohorts", { method: "POST", body: JSON.stringify({ name, term }) });
export const addCohortMember = (cohortId: string, email: string, role: CohortRole) =>
  request<Cohort>(`/api/cohorts/${cohortId}/members`, { method: "POST", body: JSON.stringify({ email, role }) });
export const removeCohortMember = (cohortId: string, userId: string) =>
  request<void>(`/api/cohorts/${cohortId}/members/${userId}`, { method: "DELETE" });
export const setVentureCohort = (ventureId: string, cohortId: string | null) =>
  request<void>(`/api/ventures/${ventureId}/cohort`, { method: "PUT", body: JSON.stringify({ cohort_id: cohortId }) });

export type VentureAccess = {
  access: "full" | "faculty_read";
  read_only: boolean;
  can_give_feedback: boolean;
  cohort_id: string | null;
};
export const getMyAccess = (ventureId: string) => request<VentureAccess>(`/api/ventures/${ventureId}/my-access`);

export type Feedback = { id: string; stage_slug: string | null; body: string; author: string | null; created_at: string };
export const listFeedback = (ventureId: string) => request<Feedback[]>(`/api/ventures/${ventureId}/feedback`);
export const giveFeedback = (ventureId: string, body: string, stageSlug: string | null) =>
  request<Feedback[]>(`/api/ventures/${ventureId}/feedback`, {
    method: "POST",
    body: JSON.stringify({ body, stage_slug: stageSlug }),
  });

export type QueueItem = {
  venture_id: string;
  title: string;
  cohort: string;
  owner: string | null;
  completed_stages: number;
  total_stages: number;
  decision_submitted: boolean;
  decision_choice: string | null;
  last_activity: string;
  last_feedback: string | null;
};
export const getReviewQueue = () =>
  request<{ cohorts: { id: string; name: string; term: string }[]; items: QueueItem[] }>("/api/faculty/queue");
