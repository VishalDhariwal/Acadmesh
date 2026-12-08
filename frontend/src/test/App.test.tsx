import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { MemoryRouter } from "react-router-dom";
import { AuthProvider } from "@/app/auth-context";
import { AppRoutes } from "@/App";
import { CourseHierarchyEditor } from "@/components/academic/CourseHierarchyEditor";
import type { CourseDetail } from "@/types/api";

describe("StudyOS Frontend Phase 1", () => {
  it("renders login screen when unauthenticated", async () => {
    render(
      <MemoryRouter initialEntries={["/"]}>
        <AuthProvider>
          <AppRoutes />
        </AuthProvider>
      </MemoryRouter>,
    );

    await waitFor(() => {
      expect(screen.getByText(/Sign in to StudyOS/i)).toBeInTheDocument();
    });
    expect(screen.getByLabelText(/University Email/i)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Sign in/i })).toBeInTheDocument();
  });

  it("renders course units, topics, prerequisites, and subtopics in CourseHierarchyEditor", async () => {
    const mockCourse: CourseDetail = {
      id: "c1",
      university_id: "u1",
      program_id: "p1",
      semester_id: "s1",
      program_name: "B.Tech CSE",
      semester_label: "Semester 5",
      code: "CS301",
      title: "Automata Theory",
      slug: "cs301-automata-theory",
      description: "Automata and formal languages",
      access_policy: "university_open",
      is_published: true,
      active_version_id: "v1",
      unit_count: 1,
      topic_count: 1,
      document_count: 0,
      is_enrolled: false,
      created_at: "2026-01-01T00:00:00Z",
      updated_at: "2026-01-01T00:00:00Z",
      units: [
        {
          id: "unit-3",
          course_id: "c1",
          unit_number: 3,
          title: "Context-Free Grammars",
          description: "CFG derivations and normal forms",
          sequence_order: 1,
          created_at: "2026-01-01T00:00:00Z",
          updated_at: "2026-01-01T00:00:00Z",
          topics: [
            {
              id: "topic-1",
              course_id: "c1",
              unit_id: "unit-3",
              title: "CFG Simplification",
              slug: "cfg-simplification",
              description: null,
              summary_text: null,
              difficulty_level: "intermediate",
              estimated_minutes: 45,
              sequence_order: 1,
              subtopics: [
                {
                  id: "sub-1",
                  topic_id: "topic-1",
                  title: "Chomsky Normal Form",
                  description: null,
                  sequence_order: 1,
                  created_at: "2026-01-01T00:00:00Z",
                },
              ],
              prerequisites: [],
              created_at: "2026-01-01T00:00:00Z",
              updated_at: "2026-01-01T00:00:00Z",
            },
          ],
        },
      ],
    };

    const onRefresh = vi.fn().mockResolvedValue(undefined);
    render(<CourseHierarchyEditor course={mockCourse} canManage={true} onRefresh={onRefresh} />);

    expect(screen.getByText(/^Unit 3$/i)).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Context-Free Grammars" })).toBeInTheDocument();
    expect(screen.getByText("CFG Simplification")).toBeInTheDocument();
    expect(screen.getByText("Chomsky Normal Form")).toBeInTheDocument();

    const unitTitleInput = screen.getByPlaceholderText("Context-Free Grammars");
    fireEvent.change(unitTitleInput, { target: { value: "Pushdown Automata" } });
    expect((unitTitleInput as HTMLInputElement).value).toBe("Pushdown Automata");
  });
});
