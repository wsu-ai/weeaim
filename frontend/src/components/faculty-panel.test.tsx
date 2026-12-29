import { fireEvent, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import messages from "../../messages/en.json";
import CohortsPage from "@/app/[locale]/cohorts/page";
import ReviewPage from "@/app/[locale]/review/page";
import { renderWithProviders, requestBody, stubApi } from "@/test/auth-helpers";
import { FacultyPanel, ReadOnlyBanner } from "./faculty-panel";

vi.mock("@/i18n/navigation", async () => (await import("@/test/auth-helpers")).navigationMock);
vi.mock("@/lib/session", () => ({
  useSession: () => ({ data: { organizations: [{ slug: "o", name: "O", role: "admin" }], active_organization: "o" } }),
  isAdmin: () => true,
}));

const F = messages.Faculty;
const C = messages.Cohorts;
const RV = messages.Review;
const BASE = "/api/ventures/v1";
const FACULTY = { access: "faculty_read", read_only: true, can_give_feedback: true, cohort_id: "c1" };
const STUDENT = { access: "full", read_only: false, can_give_feedback: false, cohort_id: null };
const NOTE = { id: "f1", stage_slug: "value_proposition", body: "Interview more tenants.", author: "Prof. Lee",
               created_at: "2026-12-29T00:00:00Z" };

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("Faculty view of a venture", () => {
  it("shows the read-only banner and lets faculty send feedback", async () => {
    const fetchMock = stubApi({
      [`${BASE}/my-access`]: { body: FACULTY },
      [`${BASE}/feedback`]: (init) => (init.method === "POST" ? { status: 201, body: [NOTE] } : { body: [] }),
    });
    renderWithProviders(
      <>
        <ReadOnlyBanner ventureId="v1" />
        <FacultyPanel ventureId="v1" stageSlug="value_proposition" />
      </>,
    );

    expect(await screen.findByTestId("read-only-banner")).toHaveTextContent(F.readOnly);
    fireEvent.change(await screen.findByLabelText(F.write), { target: { value: "Interview more tenants." } });
    fireEvent.click(screen.getByRole("button", { name: F.send }));
    expect(await screen.findByText("Interview more tenants.")).toBeInTheDocument();
    const post = fetchMock.mock.calls.find(([url, init]) => String(url).endsWith("/feedback") && (init as RequestInit)?.method === "POST")!;
    expect(JSON.parse((post[1] as RequestInit).body as string)).toEqual({ body: "Interview more tenants.", stage_slug: "value_proposition" });
  });

  it("shows the team its feedback and the cohort picker, without a feedback form", async () => {
    const fetchMock = stubApi({
      [`${BASE}/my-access`]: { body: STUDENT },
      [`${BASE}/feedback`]: { body: [NOTE] },
      ["/api/cohorts"]: { body: [{ id: "c1", name: "Venture Lab", term: "2027", my_role: "student", members: [], created_at: "" }] },
      [`${BASE}/cohort`]: { status: 204 },
    });
    renderWithProviders(
      <>
        <ReadOnlyBanner ventureId="v1" />
        <FacultyPanel ventureId="v1" stageSlug={null} />
      </>,
    );

    expect(await screen.findByText("Interview more tenants.")).toBeInTheDocument();
    expect(screen.getByTestId("feedback-list")).toHaveTextContent("Prof. Lee");
    expect(screen.queryByTestId("read-only-banner")).not.toBeInTheDocument();
    expect(screen.queryByLabelText(F.write)).not.toBeInTheDocument();
    const picker = await screen.findByRole("combobox", { name: F.cohort });
    await screen.findByRole("option", { name: "Venture Lab (2027)" });
    fireEvent.change(picker, { target: { value: "c1" } });
    await waitFor(() => expect(requestBody(fetchMock, `${BASE}/cohort`)).toEqual({ cohort_id: "c1" }));
  });
});

describe("Cohorts page", () => {
  it("creates a cohort and explains why a member can't be added", async () => {
    let cohorts: unknown[] = [];
    stubApi({
      ["/api/cohorts"]: (init) => {
        if (init.method === "POST") {
          cohorts = [{ id: "c1", name: "Venture Lab", term: "Spring", my_role: null, members: [], created_at: "" }];
          return { status: 201, body: cohorts[0] };
        }
        return { body: cohorts };
      },
      ["/api/cohorts/c1/members"]: { status: 404, body: { detail: "not_an_organization_member" } },
    });
    renderWithProviders(<CohortsPage />);

    fireEvent.change(await screen.findByLabelText(C.name), { target: { value: "Venture Lab" } });
    fireEvent.change(screen.getByLabelText(C.term), { target: { value: "Spring" } });
    fireEvent.click(screen.getByRole("button", { name: C.create }));
    expect(await screen.findByTestId("cohort-card")).toHaveTextContent("Venture Lab");
    fireEvent.change(screen.getByLabelText(C.memberEmail), { target: { value: "stranger@example.com" } });
    fireEvent.click(screen.getByRole("button", { name: C.addMember }));
    expect(await screen.findByRole("alert")).toHaveTextContent(C.notMember);
  });
});

describe("Review page", () => {
  it("lists the queue with submitted decisions marked", async () => {
    stubApi({
      ["/api/faculty/queue"]: {
        body: {
          cohorts: [{ id: "c1", name: "Venture Lab", term: "" }],
          items: [{ venture_id: "v2", title: "Repair desk", cohort: "Venture Lab", owner: "bob@test.dev", completed_stages: 15,
                    total_stages: 15, decision_submitted: true, decision_choice: "hold", last_activity: "2026-12-29T00:00:00Z",
                    last_feedback: null }],
        },
      },
    });
    renderWithProviders(<ReviewPage />);

    const item = await screen.findByTestId("queue-item");
    expect(item).toHaveTextContent("Repair desk");
    expect(item).toHaveTextContent("Decision submitted: hold");
    expect(item).toHaveTextContent(RV.noFeedbackYet);
    expect(screen.getByRole("link", { name: "Repair desk" })).toHaveAttribute("href", "/ventures/v2");
  });
});
