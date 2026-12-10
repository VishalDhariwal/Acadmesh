import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { api, localApi } from "@/api/client";
import { AuthProvider } from "@/app/auth-context";
import { KnowledgeSourceProvider } from "@/app/knowledge-source-context";
import { RuntimeProvider } from "@/app/runtime-context";
import { AppShell } from "@/components/layout/AppShell";
import { AppRoutes } from "@/App";
import { CourseHierarchyEditor } from "@/components/academic/CourseHierarchyEditor";
import { CourseProgressPanel } from "@/components/academic/CourseProgressPanel";
import { CourseContributorsPage } from "@/pages/CourseContributorsPage";
import { CourseDetailPage } from "@/pages/CourseDetailPage";
import { CoursesPage } from "@/pages/CoursesPage";
import { DesktopCatalogPage } from "@/pages/desktop/DesktopCatalogPage";
import { DesktopMCPPage } from "@/pages/desktop/DesktopMCPPage";
import { IngestionStatusPage } from "@/pages/IngestionStatusPage";
import { MCPConfigPage } from "@/pages/MCPConfigPage";
import { ProfilePage } from "@/pages/ProfilePage";
import { UploadDocumentsPage } from "@/pages/UploadDocumentsPage";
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

  it("renders UploadDocumentsPage and IngestionStatusPage with job retry control", async () => {
    vi.spyOn(api, "listCourses").mockResolvedValue([
      {
        id: "c1",
        university_id: "u1",
        program_id: null,
        semester_id: null,
        program_name: "B.Tech CSE",
        semester_label: "Semester 5",
        code: "CS301",
        title: "Automata Theory",
        slug: "cs301-automata-theory",
        description: null,
        access_policy: "university_open",
        is_published: true,
        active_version_id: null,
        unit_count: 1,
        topic_count: 1,
        document_count: 0,
        is_enrolled: false,
        created_at: "2026-01-01T00:00:00Z",
        updated_at: "2026-01-01T00:00:00Z",
      },
    ]);
    vi.spyOn(api, "getCourseDetail").mockResolvedValue({
      id: "c1",
      university_id: "u1",
      program_id: null,
      semester_id: null,
      program_name: "B.Tech CSE",
      semester_label: "Semester 5",
      code: "CS301",
      title: "Automata Theory",
      slug: "cs301-automata-theory",
      description: null,
      access_policy: "university_open",
      is_published: true,
      active_version_id: null,
      unit_count: 0,
      topic_count: 0,
      document_count: 0,
      is_enrolled: false,
      units: [],
      created_at: "2026-01-01T00:00:00Z",
      updated_at: "2026-01-01T00:00:00Z",
    });

    render(
      <MemoryRouter>
        <UploadDocumentsPage />
      </MemoryRouter>,
    );
    await waitFor(() => {
      expect(screen.getByText(/Upload Academic Materials/i)).toBeInTheDocument();
    });
    expect(screen.getByRole("button", { name: /Upload & Queue Ingestion/i })).toBeInTheDocument();

    vi.spyOn(api, "listIngestionJobs").mockResolvedValue([
      {
        id: "j1",
        document_id: "d1",
        document_version_id: "dv1",
        document_title: "Automata Lecture 3",
        course_id: "c1",
        status: "failed",
        attempt_count: 1,
        max_attempts: 3,
        error_stage: "extracting",
        error_message: "Corrupted stream",
        metrics_json: {},
        started_at: null,
        completed_at: null,
        created_at: "2026-01-01T00:00:00Z",
        updated_at: "2026-01-01T00:00:00Z",
      },
    ]);

    render(
      <MemoryRouter>
        <IngestionStatusPage />
      </MemoryRouter>,
    );
    await waitFor(() => {
      expect(screen.getByText(/Automata Lecture 3/i)).toBeInTheDocument();
    });
    expect(screen.getByRole("button", { name: /Retry/i })).toBeInTheDocument();
  });

  it("renders MCPConfigPage and generates a token", async () => {
    vi.spyOn(api, "listMcpTokens").mockResolvedValue([]);
    vi.spyOn(api, "createMcpToken").mockResolvedValue({
      raw_token: "stu_live_test_secret_12345",
      token: {
        id: "t1",
        name: "Cursor Laptop",
        token_prefix: "stu_live_test_s",
        scopes: ["mcp:read", "mcp:progress"],
        last_used_at: null,
        expires_at: null,
        revoked_at: null,
        created_at: "2026-01-01T00:00:00Z",
      },
    });

    render(
      <MemoryRouter>
        <MCPConfigPage />
      </MemoryRouter>,
    );

    await waitFor(() => {
      expect(screen.getByText(/Generate MCP Access Token/i)).toBeInTheDocument();
    });
    fireEvent.change(screen.getByLabelText(/Client \/ Device Name/i), {
      target: { value: "Cursor Laptop" },
    });
    fireEvent.click(screen.getByRole("button", { name: /Generate Token/i }));

    await waitFor(() => {
      expect(screen.getByText(/^stu_live_test_secret_12345$/i)).toBeInTheDocument();
    });
  });

  it("renders CourseContributorsPage verification queue and contributors", async () => {
    vi.spyOn(api, "listCourses").mockResolvedValue([
      {
        id: "c1",
        university_id: "u1",
        program_id: null,
        semester_id: null,
        program_name: "B.Tech CSE",
        semester_label: "Semester 5",
        code: "CS301",
        title: "Automata Theory",
        slug: "cs301-automata-theory",
        description: null,
        access_policy: "university_open",
        is_published: true,
        active_version_id: null,
        unit_count: 1,
        topic_count: 1,
        document_count: 1,
        is_enrolled: false,
        created_at: "2026-01-01T00:00:00Z",
        updated_at: "2026-01-01T00:00:00Z",
      },
    ]);
    vi.spyOn(api, "listVerificationQueue").mockResolvedValue([
      {
        document_id: "d1",
        course_id: "c1",
        course_code: "CS301",
        course_title: "Automata Theory",
        title: "Pending TA Slides",
        original_filename: "ta.pptx",
        content_type: "professor_ppt",
        attribution_author: "Prof. Sharma",
        attribution_source: null,
        license_type: "Fair Use",
        uploader_name: "TA",
        uploader_email: "ta@bennett.edu.in",
        verification_status: "pending_review",
        latest_job_status: "completed",
        created_at: "2026-01-01T00:00:00Z",
      },
    ]);
    vi.spyOn(api, "listContributors").mockResolvedValue([]);
    vi.spyOn(api, "listCourseVersions").mockResolvedValue([]);

    render(
      <MemoryRouter>
        <AuthProvider>
          <CourseContributorsPage />
        </AuthProvider>
      </MemoryRouter>,
    );

    await waitFor(() => {
      expect(screen.getByText(/Pending TA Slides/i)).toBeInTheDocument();
    });
    expect(screen.getByRole("button", { name: /Approve/i })).toBeInTheDocument();
  });

  it("renders CourseProgressPanel with progress stats, recommendation, and private notes", async () => {
    vi.spyOn(api, "getCourseProgress").mockResolvedValue({
      course_id: "c1",
      last_studied_topic_id: "t1",
      last_studied_topic_title: "DFA Basics",
      last_studied_at: "2026-01-01T00:00:00Z",
      stats: {
        total_topics: 2,
        completed: 1,
        in_progress: 1,
        not_started: 0,
        marked_for_revision: 1,
      },
      topics: [
        {
          topic_id: "t1",
          unit_id: "u1",
          unit_number: 1,
          unit_title: "Finite Automata",
          title: "DFA Basics",
          sequence_order: 1,
          status: "completed",
          difficulty: "easy",
          marked_for_revision: false,
          revision_count: 0,
          last_interacted_at: "2026-01-01T00:00:00Z",
          completed_at: "2026-01-01T00:00:00Z",
        },
        {
          topic_id: "t2",
          unit_id: "u1",
          unit_number: 1,
          unit_title: "Finite Automata",
          title: "DFA Minimization",
          sequence_order: 2,
          status: "in_progress",
          difficulty: "hard",
          marked_for_revision: true,
          revision_count: 1,
          last_interacted_at: "2026-01-01T00:00:00Z",
          completed_at: null,
        },
      ],
    });
    vi.spyOn(api, "getNextLearningTopic").mockResolvedValue({
      course_id: "c1",
      recommended_topic: {
        topic_id: "t2",
        unit_id: "u1",
        unit_number: 1,
        unit_title: "Finite Automata",
        title: "DFA Minimization",
        sequence_order: 2,
        status: "in_progress",
        difficulty: "hard",
        marked_for_revision: true,
        revision_count: 1,
        last_interacted_at: null,
        completed_at: null,
      },
      reason: "continuation",
      blocked_topics_count: 0,
      revision_due_count: 1,
    });
    vi.spyOn(api, "listCourseNotes").mockResolvedValue([
      {
        id: "n1",
        user_id: "user1",
        course_id: "c1",
        unit_id: null,
        topic_id: "t2",
        title: "Table Filling Trick",
        content_md: "Split accepting states first.",
        is_private: true,
        created_at: "2026-01-01T00:00:00Z",
        updated_at: "2026-01-01T00:00:00Z",
      },
    ]);

    render(<CourseProgressPanel courseId="c1" />);
    await waitFor(() => {
      expect(screen.getByText(/My Learning Progress/i)).toBeInTheDocument();
    });
    expect(screen.getByText(/Next: DFA Minimization/i)).toBeInTheDocument();
    expect(screen.getByText(/Table Filling Trick/i)).toBeInTheDocument();
  });

  it("renders CoursesPage with My Semester / My Academic Year / All Semesters filter switcher", async () => {
    vi.spyOn(api, "getUniversity").mockResolvedValue({
      id: "u1",
      name: "Bennett University",
      slug: "bennett-university",
      email_domains: ["bennett.edu.in"],
      is_active: true,
      created_at: "2026-01-01T00:00:00Z",
      updated_at: "2026-01-01T00:00:00Z",
    });
    vi.spyOn(api, "listPrograms").mockResolvedValue([]);
    vi.spyOn(api, "listAcademicYears").mockResolvedValue([]);
    vi.spyOn(api, "listSemesters").mockResolvedValue([]);
    const listCoursesSpy = vi.spyOn(api, "listCourses").mockResolvedValue([
      {
        id: "c1",
        university_id: "u1",
        program_id: "p1",
        semester_id: "s5",
        program_name: "B.Tech CSE",
        semester_label: "Semester 5",
        semester_number: 5,
        academic_year_label: "2026-27",
        code: "CS301",
        title: "Automata Theory",
        slug: "cs301",
        description: null,
        academic_session: "Monsoon 2026",
        access_policy: "university_open",
        is_published: true,
        active_version_id: null,
        unit_count: 3,
        topic_count: 5,
        document_count: 2,
        is_enrolled: true,
        created_at: "2026-01-01T00:00:00Z",
        updated_at: "2026-01-01T00:00:00Z",
      },
    ]);

    render(
      <MemoryRouter>
        <AuthProvider>
          <CoursesPage />
        </AuthProvider>
      </MemoryRouter>,
    );

    await waitFor(() => {
      expect(screen.getByText(/Automata Theory/i)).toBeInTheDocument();
    });
    expect(listCoursesSpy).toHaveBeenCalledWith(expect.objectContaining({ scope: "my_semester" }));

    fireEvent.click(screen.getByRole("button", { name: "My Academic Year" }));
    await waitFor(() => {
      expect(listCoursesSpy).toHaveBeenCalledWith(
        expect.objectContaining({ scope: "my_academic_year" }),
      );
    });

    fireEvent.click(screen.getByRole("button", { name: "All Semesters" }));
    await waitFor(() => {
      expect(listCoursesSpy).toHaveBeenCalledWith(
        expect.objectContaining({ scope: "all_semesters" }),
      );
    });
  });

  it("renders ProfilePage with admission batch separated from current study year and semester", async () => {
    vi.spyOn(api, "getProfile").mockResolvedValue({
      user: {
        id: "u1",
        university_id: "uni1",
        email: "student@bennett.edu.in",
        full_name: "Student B",
        student_roll_no: "E24CSE01",
        program_id: "p1",
        admission_batch_year: 2024,
        current_academic_year_id: "y1",
        current_year_of_study: 3,
        current_semester_number: 5,
        preferred_knowledge_source: "shared",
        is_active: true,
        is_verified: true,
        roles: ["student"],
        last_login_at: null,
        created_at: "2026-01-01T00:00:00Z",
      },
      university_name: "Bennett University",
      university_slug: "bennett-university",
      program_name: "B.Tech CSE",
      program_code: "BTECH-CSE",
      academic_year_label: "2026-27",
      computed_year_of_study: 3,
      computed_semester_number: 5,
      year_of_study_label: "Third Year",
      is_progression_overridden: false,
    });
    vi.spyOn(api, "listPrograms").mockResolvedValue([
      {
        id: "p1",
        university_id: "uni1",
        name: "B.Tech CSE",
        code: "BTECH-CSE",
        degree_type: "B.Tech",
        duration_years: 4,
        created_at: "2026-01-01T00:00:00Z",
      },
    ]);
    vi.spyOn(api, "listAcademicYears").mockResolvedValue([
      {
        id: "y1",
        university_id: "uni1",
        label: "2026-27",
        start_date: "2026-07-15",
        end_date: "2027-05-30",
        is_current: true,
        created_at: "2026-01-01T00:00:00Z",
      },
    ]);

    render(
      <MemoryRouter>
        <AuthProvider>
          <ProfilePage />
        </AuthProvider>
      </MemoryRouter>,
    );

    await waitFor(() => {
      expect(screen.getByText(/Academic Profile/i)).toBeInTheDocument();
    });
    expect(screen.getByText(/Third Year/i)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Recompute from Batch & Session/i })).toBeInTheDocument();
  });

  it("renders UploadDocumentsPage guided academic classification and CourseDetailPage metadata", async () => {
    vi.spyOn(api, "getUniversity").mockResolvedValue({
      id: "u1",
      name: "Bennett University",
      slug: "bennett-university",
      email_domains: ["bennett.edu.in"],
      is_active: true,
      created_at: "2026-01-01T00:00:00Z",
      updated_at: "2026-01-01T00:00:00Z",
    });
    vi.spyOn(api, "listPrograms").mockResolvedValue([]);
    vi.spyOn(api, "listAcademicYears").mockResolvedValue([]);
    vi.spyOn(api, "listSemesters").mockResolvedValue([]);
    vi.spyOn(api, "listCourses").mockResolvedValue([]);
    vi.spyOn(api, "listCourseDocuments").mockResolvedValue([]);
    vi.spyOn(api, "getCourseDetail").mockResolvedValue({
      id: "c1",
      university_id: "u1",
      university_name: "Bennett University",
      program_id: "p1",
      semester_id: "s5",
      program_name: "B.Tech CSE",
      academic_year_label: "2026-27",
      semester_label: "Semester 5",
      academic_session: "Monsoon 2026",
      embedding_model_name: "BAAI/bge-small-en-v1.5",
      embedding_dimension: 384,
      mcp_available: true,
      code: "CS301",
      title: "Automata Theory",
      slug: "cs301",
      description: "Automata",
      access_policy: "university_open",
      is_published: true,
      active_version_id: null,
      unit_count: 2,
      topic_count: 4,
      document_count: 1,
      is_enrolled: true,
      units: [],
      created_at: "2026-01-01T00:00:00Z",
      updated_at: "2026-01-01T00:00:00Z",
    });

    render(
      <MemoryRouter>
        <UploadDocumentsPage />
      </MemoryRouter>,
    );
    await waitFor(() => {
      expect(screen.getByText(/Step 1: Academic Classification & Course Selection/i)).toBeInTheDocument();
    });
    expect(screen.getByLabelText(/Professor \/ Course Instructor/i)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Course Not Listed\? Request \/ Create/i })).toBeInTheDocument();
    expect(
      screen.getByText(/Import Pre-Processed StudyOS Course Package/i),
    ).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Validate Package/i })).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: /Import Package \(Zero Recompute\)/i }),
    ).toBeInTheDocument();

    render(
      <MemoryRouter initialEntries={["/courses/c1"]}>
        <AuthProvider>
          <Routes>
            <Route path="/courses/:courseId" element={<CourseDetailPage />} />
          </Routes>
        </AuthProvider>
      </MemoryRouter>,
    );
    await waitFor(() => {
      expect(screen.getByText(/Course Metadata & Classification/i)).toBeInTheDocument();
    });
    expect(screen.getByText(/MCP Available/i)).toBeInTheDocument();
    expect(screen.getByText(/Monsoon 2026/i)).toBeInTheDocument();
  });

  it("renders Knowledge Source Selector in AppShell, explicit unavailable state in CoursesPage, and Mode A/B/C in MCPConfigPage", async () => {
    vi.spyOn(api, "getUniversity").mockResolvedValue({
      id: "u1",
      name: "Bennett University",
      slug: "bennett-university",
      email_domains: ["bennett.edu.in"],
      is_active: true,
      created_at: "2026-01-01T00:00:00Z",
      updated_at: "2026-01-01T00:00:00Z",
    });
    vi.spyOn(api, "listPrograms").mockResolvedValue([]);
    vi.spyOn(api, "listAcademicYears").mockResolvedValue([]);
    vi.spyOn(api, "listSemesters").mockResolvedValue([]);
    vi.spyOn(api, "listCourses").mockResolvedValue([
      {
        id: "c1",
        university_id: "u1",
        program_id: "p1",
        semester_id: "s5",
        program_name: "B.Tech CSE",
        academic_year_label: "2026-27",
        semester_label: "Semester 5",
        academic_session: "Monsoon 2026",
        code: "CS301",
        title: "Automata Theory",
        slug: "cs301",
        description: null,
        access_policy: "university_open",
        is_published: true,
        active_version_id: null,
        unit_count: 1,
        topic_count: 2,
        document_count: 1,
        is_enrolled: true,
        created_at: "2026-01-01T00:00:00Z",
        updated_at: "2026-01-01T00:00:00Z",
      },
    ]);
    vi.spyOn(localApi, "probeHealth").mockRejectedValue(new Error("offline"));
    vi.spyOn(localApi, "listCourses").mockRejectedValue(new Error("offline"));
    vi.spyOn(api, "listMcpTokens").mockResolvedValue([]);

    render(
      <MemoryRouter initialEntries={["/courses"]}>
        <AuthProvider>
          <KnowledgeSourceProvider>
            <Routes>
              <Route element={<AppShell />}>
                <Route path="/courses" element={<CoursesPage />} />
              </Route>
            </Routes>
          </KnowledgeSourceProvider>
        </AuthProvider>
      </MemoryRouter>,
    );

    await waitFor(() => {
      expect(screen.getByText(/Shared University Library/i)).toBeInTheDocument();
    });
    expect(screen.getByText(/My Local Knowledge/i)).toBeInTheDocument();
    expect(screen.getByText(/Both Sources/i)).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /Both Sources/i }));
    await waitFor(() => {
      expect(screen.getByText(/SOURCE_UNAVAILABLE/i)).toBeInTheDocument();
    });
    expect(
      screen.getByRole("button", { name: /Switch to Shared University Library/i }),
    ).toBeInTheDocument();

    render(
      <MemoryRouter>
        <MCPConfigPage />
      </MemoryRouter>,
    );
    await waitFor(() => {
      expect(screen.getByText(/Mode A: Remote Shared MCP Snippet/i)).toBeInTheDocument();
    });
    expect(screen.getByText(/Mode B: Private Local Knowledge MCP/i)).toBeInTheDocument();
    expect(screen.getByText(/Mode C: Combined Local \+ Shared MCP Bridge/i)).toBeInTheDocument();
  });

  it("renders Desktop zero-login Onboarding Wizard when desktop runtime is active", async () => {
    window.__STUDYOS_DESKTOP__ = {
      isDesktop: true,
      sidecarUrl: "http://127.0.0.1:8765",
      mcpHttpUrl: "http://127.0.0.1:8765/mcp",
    };
    vi.spyOn(localApi, "probeHealth").mockResolvedValue({
      status: "ok",
      mode: "mode_b_local",
      kb_dir: "/tmp/kb",
      courses_count: 0,
      documents_count: 0,
      notes_count: 0,
      chunks_count: 0,
      embedding_model: "BAAI/bge-small-en-v1.5",
      embedding_dimension: 384,
      shared_bridge_configured: false,
    });
    vi.spyOn(localApi, "getProfile").mockResolvedValue({
      university_slug: null,
      university_name: null,
      program_code: null,
      program_name: null,
      degree_type: null,
      branch_code: null,
      branch_name: null,
      admission_batch_year: null,
      academic_year_label: null,
      current_semester_number: null,
      onboarding_completed: false,
      updated_at: null,
    });
    vi.spyOn(localApi, "getCatalogTree").mockResolvedValue({
      schema_version: "studyos.catalog.v1",
      catalog_id: "example",
      catalog_version: 1,
      generated_at: "2026-01-01T00:00:00Z",
      universities: [
        {
          slug: "example-university",
          name: "Example University",
          programs: [
            {
              code: "BTECH",
              name: "B.Tech",
              degree_type: "B.Tech",
              duration_years: 4,
              branches: [{ code: "CSE", name: "Computer Science", description: null }],
              academic_years: [
                {
                  label: "2026-27",
                  progression_order: 1,
                  semesters: [{ number: 3, label: "Semester 3" }],
                },
              ],
            },
          ],
        },
      ],
    });

    try {
      render(
        <MemoryRouter initialEntries={["/"]}>
          <RuntimeProvider>
            <AuthProvider>
              <AppRoutes />
            </AuthProvider>
          </RuntimeProvider>
        </MemoryRouter>,
      );

      await waitFor(() => {
        expect(screen.getByText(/Welcome to StudyOS Desktop/i)).toBeInTheDocument();
      });
      expect(screen.getByText(/no server login required/i)).toBeInTheDocument();
      expect(screen.getByRole("button", { name: /Continue to My Subjects/i })).toBeInTheDocument();
    } finally {
      delete window.__STUDYOS_DESKTOP__;
    }
  });

  it("renders Desktop Catalog with Add to MCP and Local MCP Connect with provenance inspector", async () => {
    window.__STUDYOS_DESKTOP__ = {
      isDesktop: true,
      sidecarUrl: "http://127.0.0.1:8765",
      mcpHttpUrl: "http://127.0.0.1:8765/mcp",
    };
    vi.spyOn(localApi, "probeHealth").mockResolvedValue({
      status: "ok",
      mode: "mode_b_local",
      kb_dir: "/tmp/kb",
      courses_count: 1,
      documents_count: 1,
      notes_count: 1,
      chunks_count: 4,
      embedding_model: "BAAI/bge-small-en-v1.5",
      embedding_dimension: 384,
      shared_bridge_configured: false,
    });
    vi.spyOn(localApi, "getProfile").mockResolvedValue({
      university_slug: "example-university",
      university_name: "Example University",
      program_code: "BTECH",
      program_name: "B.Tech",
      degree_type: "B.Tech",
      branch_code: "CSE",
      branch_name: "Computer Science",
      admission_batch_year: 2025,
      academic_year_label: "2026-27",
      current_semester_number: 3,
      onboarding_completed: true,
      updated_at: "2026-01-01T00:00:00Z",
    });
    vi.spyOn(localApi, "getCatalog").mockResolvedValue([
      {
        course_id: "c-dsa",
        course_code: "CS201",
        course_title: "Data Structures and Algorithms",
        description: null,
        university_slug: "example-university",
        university_name: "Example University",
        program_code: "BTECH",
        program_name: "B.Tech",
        branch_code: "CSE",
        branch_name: "CSE",
        academic_year_label: "2026-27",
        semester_number: 3,
        semester_label: "Semester 3",
        academic_session: null,
        latest_version_label: "v1.0",
        package_mode: "processed",
        vector_encoding: "float16",
        archive_size_bytes: 2048,
        documents_count: 2,
        chunks_count: 10,
        package_url: "packages/cs201/v1.studyos.zip",
        package_status: "available",
        installed_version_label: null,
        selected_for_mcp: false,
        personal_documents_count: 0,
        personal_notes_count: 0,
      },
    ]);
    vi.spyOn(localApi, "getSyncStatus").mockResolvedValue([]);
    vi.spyOn(localApi, "checkUpdates").mockResolvedValue({
      checked_at: "2026-01-01T00:00:00Z",
      updates_available_count: 1,
      updates: [
        {
          course_id: "c-dsa",
          course_code: "CS201",
          course_title: "Data Structures and Algorithms",
          installed_version_label: "v1.0",
          latest_version_label: "v2.0",
          installed_checksum: "a".repeat(64),
          latest_checksum: "b".repeat(64),
          archive_size_bytes: 2048,
          changelog: "Added Graph Traversals",
          has_rollback_backup: false,
          backup_version_label: null,
        },
      ],
    });
    vi.spyOn(localApi, "listSelectedMcpCourses").mockResolvedValue([
      {
        course_id: "c-dsa",
        course_code: "CS201",
        course_title: "Data Structures and Algorithms",
        knowledge_source: "shared",
        selected_at: "2026-01-01T00:00:00Z",
      },
    ]);

    try {
      render(
        <MemoryRouter>
          <RuntimeProvider>
            <DesktopCatalogPage />
          </RuntimeProvider>
        </MemoryRouter>,
      );

      await waitFor(() => {
        expect(screen.getByText(/CS201 — Data Structures and Algorithms/i)).toBeInTheDocument();
      });
      expect(screen.getByRole("button", { name: /Add to MCP/i })).toBeInTheDocument();
      expect(screen.getByRole("button", { name: /Download All Selected/i })).toBeInTheDocument();

      render(
        <MemoryRouter>
          <RuntimeProvider>
            <DesktopMCPPage />
          </RuntimeProvider>
        </MemoryRouter>,
      );

      await waitFor(() => {
        expect(screen.getByText(/Local MCP Connect & Inspector/i)).toBeInTheDocument();
      });
      expect(screen.getByText(/Claude Desktop \/ Cursor/i)).toBeInTheDocument();
      expect(screen.getByText(/Cloud browser apps/i)).toBeInTheDocument();
    } finally {
      delete window.__STUDYOS_DESKTOP__;
    }
  });
});
