import type {
  AcademicOptions,
  AcademicProgram,
  AcademicYear,
  Course,
  CourseContributor,
  CourseDetail,
  CourseDiscoveryScope,
  CourseLearningProgress,
  CourseUnit,
  CourseVersion,
  DashboardSummary,
  DocumentChunk,
  DocumentContentType,
  DocumentDetail,
  DocumentItem,
  DocumentReport,
  DocumentUploadResponse,
  KnowledgeSource,
  MCPTokenCreateResponse,
  MCPTokenItem,
  NextTopicRecommendation,
  ProcessingJob,
  RetrievalQueryResponse,
  Semester,
  StudentNote,
  StudentProfile,
  StudentSummary,
  Subtopic,
  SystemSettings,
  TokenPairResponse,
  Topic,
  TopicDifficulty,
  TopicPrerequisite,
  TopicProgressStatus,
  University,
  User,
  VerificationQueueItem,
} from "@/types/api";

const API_BASE = import.meta.env.VITE_API_BASE_URL || "/api/v1";

const ACCESS_KEY = "studyos_access_token";
const REFRESH_KEY = "studyos_refresh_token";

export class ApiError extends Error {
  status: number;
  code: string;

  constructor(status: number, code: string, message: string) {
    super(message);
    this.status = status;
    this.code = code;
  }
}

export function getStoredTokens() {
  return {
    accessToken: localStorage.getItem(ACCESS_KEY),
    refreshToken: localStorage.getItem(REFRESH_KEY),
  };
}

export function storeTokens(accessToken: string, refreshToken: string) {
  localStorage.setItem(ACCESS_KEY, accessToken);
  localStorage.setItem(REFRESH_KEY, refreshToken);
}

export function clearTokens() {
  localStorage.removeItem(ACCESS_KEY);
  localStorage.removeItem(REFRESH_KEY);
}

let refreshPromise: Promise<boolean> | null = null;

async function attemptRefresh(): Promise<boolean> {
  if (refreshPromise) return refreshPromise;
  const { refreshToken } = getStoredTokens();
  if (!refreshToken) return false;

  refreshPromise = (async () => {
    try {
      const resp = await fetch(`${API_BASE}/auth/refresh`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ refresh_token: refreshToken }),
      });
      if (!resp.ok) {
        clearTokens();
        return false;
      }
      const data = (await resp.json()) as TokenPairResponse;
      storeTokens(data.access_token, data.refresh_token);
      return true;
    } catch {
      clearTokens();
      return false;
    } finally {
      refreshPromise = null;
    }
  })();

  return refreshPromise;
}

async function request<T>(path: string, init: RequestInit = {}, retry = true): Promise<T> {
  const { accessToken } = getStoredTokens();
  const headers = new Headers(init.headers);
  if (!headers.has("Content-Type") && init.body && !(init.body instanceof FormData)) {
    headers.set("Content-Type", "application/json");
  }
  if (accessToken) {
    headers.set("Authorization", `Bearer ${accessToken}`);
  }

  const resp = await fetch(`${API_BASE}${path}`, { ...init, headers });
  if (resp.status === 401 && retry && !path.startsWith("/auth/login")) {
    const refreshed = await attemptRefresh();
    if (refreshed) {
      return request<T>(path, init, false);
    }
  }

  if (!resp.ok) {
    let code = "HTTP_ERROR";
    let message = `Request failed (${resp.status})`;
    try {
      const errBody = await resp.json();
      if (errBody?.error) {
        code = errBody.error.code || code;
        message = errBody.error.message || message;
      }
    } catch {
      // ignore non-json error bodies
    }
    throw new ApiError(resp.status, code, message);
  }

  if (resp.status === 204) return undefined as T;
  return (await resp.json()) as T;
}

export const api = {
  // Auth
  login: (email: string, password: string) =>
    request<TokenPairResponse>("/auth/login", {
      method: "POST",
      body: JSON.stringify({ email, password }),
    }),
  register: (payload: {
    email: string;
    password: string;
    full_name: string;
    student_roll_no?: string;
    program_id?: string | null;
    admission_batch_year?: number | null;
    current_academic_year_id?: string | null;
    current_year_of_study?: number | null;
    current_semester_number?: number | null;
  }) =>
    request<TokenPairResponse>("/auth/register", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  getAcademicOptions: () => request<AcademicOptions>("/auth/academic-options"),
  getProfile: () => request<StudentProfile>("/auth/profile"),
  updateProfile: (payload: {
    full_name?: string;
    student_roll_no?: string | null;
    program_id?: string | null;
    admission_batch_year?: number | null;
    current_academic_year_id?: string | null;
    current_year_of_study?: number | null;
    current_semester_number?: number | null;
    preferred_knowledge_source?: KnowledgeSource;
    recompute_progression?: boolean;
  }) =>
    request<StudentProfile>("/auth/profile", {
      method: "PATCH",
      body: JSON.stringify(payload),
    }),
  logout: (refreshToken: string | null) =>
    request<{ message: string }>("/auth/logout", {
      method: "POST",
      body: JSON.stringify({ refresh_token: refreshToken }),
    }),
  me: () => request<User>("/auth/me"),

  // University & Structure
  getUniversity: () => request<University>("/university"),
  updateUniversity: (payload: { name?: string; email_domains?: string[] }) =>
    request<University>("/university", { method: "PATCH", body: JSON.stringify(payload) }),
  listPrograms: () => request<AcademicProgram[]>("/programs"),
  createProgram: (payload: {
    name: string;
    code: string;
    degree_type?: string;
    duration_years?: number;
  }) =>
    request<AcademicProgram>("/programs", { method: "POST", body: JSON.stringify(payload) }),
  deleteProgram: (id: string) =>
    request<{ message: string }>(`/programs/${id}`, { method: "DELETE" }),
  listAcademicYears: () => request<AcademicYear[]>("/academic-years"),
  createAcademicYear: (payload: { label: string; is_current: boolean }) =>
    request<AcademicYear>("/academic-years", { method: "POST", body: JSON.stringify(payload) }),
  listSemesters: (programId?: string) =>
    request<Semester[]>(programId ? `/semesters?program_id=${programId}` : "/semesters"),
  createSemester: (payload: {
    program_id: string;
    academic_year_id: string;
    number: number;
    label: string;
  }) => request<Semester>("/semesters", { method: "POST", body: JSON.stringify(payload) }),

  // Courses & Hierarchy
  listCourses: (params?: {
    university_id?: string;
    program_id?: string;
    academic_year_id?: string;
    semester_id?: string;
    semester_number?: number;
    academic_session?: string;
    scope?: CourseDiscoveryScope;
    search?: string;
  }) => {
    const qs = new URLSearchParams();
    if (params?.university_id) qs.set("university_id", params.university_id);
    if (params?.program_id) qs.set("program_id", params.program_id);
    if (params?.academic_year_id) qs.set("academic_year_id", params.academic_year_id);
    if (params?.semester_id) qs.set("semester_id", params.semester_id);
    if (params?.semester_number !== undefined)
      qs.set("semester_number", String(params.semester_number));
    if (params?.academic_session) qs.set("academic_session", params.academic_session);
    if (params?.scope) qs.set("scope", params.scope);
    if (params?.search) qs.set("search", params.search);
    const suffix = qs.toString() ? `?${qs.toString()}` : "";
    return request<Course[]>(`/courses${suffix}`);
  },
  createCourse: (payload: {
    code: string;
    title: string;
    description?: string;
    program_id?: string | null;
    semester_id?: string | null;
    academic_session?: string | null;
    section?: string | null;
    access_policy?: "university_open" | "enrollment_required" | "invite_only";
    is_published?: boolean;
  }) => request<Course>("/courses", { method: "POST", body: JSON.stringify(payload) }),
  getCourseDetail: (courseId: string) => request<CourseDetail>(`/courses/${courseId}`),
  updateCourse: (
    courseId: string,
    payload: Partial<{
      code: string;
      title: string;
      description: string;
      access_policy: "university_open" | "enrollment_required" | "invite_only";
      is_published: boolean;
    }>,
  ) => request<Course>(`/courses/${courseId}`, { method: "PATCH", body: JSON.stringify(payload) }),
  deleteCourse: (courseId: string) =>
    request<{ message: string }>(`/courses/${courseId}`, { method: "DELETE" }),
  requestCourse: (payload: {
    code: string;
    title: string;
    description?: string;
    program_id: string;
    semester_id: string;
    academic_session?: string;
    section?: string;
  }) => request<Course>("/courses/requests", { method: "POST", body: JSON.stringify(payload) }),
  listCourseRequests: () => request<Course[]>("/courses/requests"),
  reviewCourseRequest: (courseId: string, action: "approve" | "reject") =>
    request<Course>(`/courses/requests/${courseId}`, {
      method: "PATCH",
      body: JSON.stringify({ action }),
    }),

  createUnit: (
    courseId: string,
    payload: { unit_number?: number; title: string; description?: string },
  ) =>
    request<CourseUnit>(`/courses/${courseId}/units`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  updateUnit: (
    unitId: string,
    payload: { unit_number?: number; title?: string; description?: string },
  ) => request<CourseUnit>(`/units/${unitId}`, { method: "PATCH", body: JSON.stringify(payload) }),
  deleteUnit: (unitId: string) =>
    request<{ message: string }>(`/units/${unitId}`, { method: "DELETE" }),
  reorderUnits: (courseId: string, orderedIds: string[]) =>
    request<{ message: string }>(`/courses/${courseId}/units/reorder`, {
      method: "POST",
      body: JSON.stringify({ ordered_ids: orderedIds }),
    }),

  createTopic: (
    unitId: string,
    payload: {
      title: string;
      description?: string;
      summary_text?: string;
      difficulty_level?: "beginner" | "intermediate" | "advanced";
      estimated_minutes?: number;
    },
  ) =>
    request<Topic>(`/units/${unitId}/topics`, { method: "POST", body: JSON.stringify(payload) }),
  deleteTopic: (topicId: string) =>
    request<{ message: string }>(`/topics/${topicId}`, { method: "DELETE" }),
  setTopicPrerequisites: (
    topicId: string,
    prerequisites: Array<{ prerequisite_topic_id: string; strength: "required" | "recommended" }>,
  ) =>
    request<TopicPrerequisite[]>(`/topics/${topicId}/prerequisites`, {
      method: "PUT",
      body: JSON.stringify({ prerequisites }),
    }),
  createSubtopic: (topicId: string, payload: { title: string; description?: string }) =>
    request<Subtopic>(`/topics/${topicId}/subtopics`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  deleteSubtopic: (subtopicId: string) =>
    request<{ message: string }>(`/subtopics/${subtopicId}`, { method: "DELETE" }),

  // Dashboard & Admin
  getDashboardSummary: () => request<DashboardSummary>("/dashboard/summary"),
  listStudents: (search?: string) =>
    request<StudentSummary[]>(
      search ? `/admin/students?search=${encodeURIComponent(search)}` : "/admin/students",
    ),
  updateUserRoles: (userId: string, roles: string[]) =>
    request<User>(`/admin/users/${userId}/roles`, {
      method: "PATCH",
      body: JSON.stringify({ roles }),
    }),
  updateUserStatus: (userId: string, is_active: boolean) =>
    request<{ message: string }>(`/admin/users/${userId}/status`, {
      method: "PATCH",
      body: JSON.stringify({ is_active }),
    }),
  getSystemSettings: () => request<SystemSettings>("/admin/settings"),

  // Documents & Ingestion
  uploadCourseDocument: (
    courseId: string,
    payload: {
      file: File;
      title?: string;
      content_type: DocumentContentType;
      unit_id?: string;
      topic_id?: string;
      instructor_name?: string;
      course_section?: string;
      attribution_author?: string;
      attribution_source?: string;
      license_type?: string;
      expected_university_id?: string;
      expected_program_id?: string;
      expected_semester_id?: string;
      require_classified_course?: boolean;
      classification_confirmed?: boolean;
    },
  ) => {
    const form = new FormData();
    form.append("file", payload.file);
    form.append("content_type", payload.content_type);
    if (payload.title) form.append("title", payload.title);
    if (payload.unit_id) form.append("unit_id", payload.unit_id);
    if (payload.topic_id) form.append("topic_id", payload.topic_id);
    if (payload.instructor_name) form.append("instructor_name", payload.instructor_name);
    if (payload.course_section) form.append("course_section", payload.course_section);
    if (payload.attribution_author) form.append("attribution_author", payload.attribution_author);
    if (payload.attribution_source) form.append("attribution_source", payload.attribution_source);
    if (payload.license_type) form.append("license_type", payload.license_type);
    if (payload.expected_university_id)
      form.append("expected_university_id", payload.expected_university_id);
    if (payload.expected_program_id) form.append("expected_program_id", payload.expected_program_id);
    if (payload.expected_semester_id)
      form.append("expected_semester_id", payload.expected_semester_id);
    if (payload.require_classified_course !== undefined)
      form.append("require_classified_course", String(payload.require_classified_course));
    if (payload.classification_confirmed !== undefined)
      form.append("classification_confirmed", String(payload.classification_confirmed));
    return request<DocumentUploadResponse>(`/courses/${courseId}/documents`, {
      method: "POST",
      body: form,
    });
  },
  listCourseDocuments: (
    courseId: string,
    params?: { content_type?: string; verification_status?: string },
  ) => {
    const qs = new URLSearchParams();
    if (params?.content_type) qs.set("content_type", params.content_type);
    if (params?.verification_status) qs.set("verification_status", params.verification_status);
    const suffix = qs.toString() ? `?${qs.toString()}` : "";
    return request<DocumentItem[]>(`/courses/${courseId}/documents${suffix}`);
  },
  getDocumentDetail: (docId: string) => request<DocumentDetail>(`/documents/${docId}`),
  downloadDocumentBlob: async (docId: string): Promise<Blob> => {
    const { accessToken } = getStoredTokens();
    const resp = await fetch(`${API_BASE}/documents/${docId}/download`, {
      headers: accessToken ? { Authorization: `Bearer ${accessToken}` } : {},
    });
    if (!resp.ok) throw new ApiError(resp.status, "DOWNLOAD_FAILED", "Failed to download file");
    return resp.blob();
  },
  updateDocument: (
    docId: string,
    payload: Partial<{
      title: string;
      unit_id: string;
      topic_id: string;
      content_type: DocumentContentType;
      verification_status: string;
    }>,
  ) =>
    request<DocumentItem>(`/documents/${docId}`, {
      method: "PATCH",
      body: JSON.stringify(payload),
    }),
  deleteDocument: (docId: string) =>
    request<{ message: string }>(`/documents/${docId}`, { method: "DELETE" }),
  listDocumentChunks: (docId: string) => request<DocumentChunk[]>(`/documents/${docId}/chunks`),
  updateChunk: (
    chunkId: string,
    payload: Partial<{ unit_id: string; topic_id: string; pedagogical_type: string }>,
  ) =>
    request<DocumentChunk>(`/chunks/${chunkId}`, {
      method: "PATCH",
      body: JSON.stringify(payload),
    }),
  reprocessDocument: (docId: string) =>
    request<ProcessingJob>(`/documents/${docId}/reprocess`, { method: "POST" }),
  listIngestionJobs: (params?: { status?: string; course_id?: string }) => {
    const qs = new URLSearchParams();
    if (params?.status) qs.set("status", params.status);
    if (params?.course_id) qs.set("course_id", params.course_id);
    const suffix = qs.toString() ? `?${qs.toString()}` : "";
    return request<ProcessingJob[]>(`/ingestion/jobs${suffix}`);
  },
  retryIngestionJob: (jobId: string) =>
    request<ProcessingJob>(`/ingestion/jobs/${jobId}/retry`, { method: "POST" }),

  // Retrieval
  queryRetrieval: (payload: {
    course_id: string;
    query: string;
    top_k?: number;
    mode?: "hybrid" | "vector_only" | "fts_only";
    rerank?: boolean;
    source?: import("@/types/api").KnowledgeSource;
    local_gateway_url?: string;
    local_course_code?: string;
  }) =>
    request<RetrievalQueryResponse>("/retrieval/query", {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  // MCP Tokens
  listMcpTokens: () => request<MCPTokenItem[]>("/mcp-tokens"),
  createMcpToken: (payload: { name: string; scopes: string[]; expires_in_days?: number }) =>
    request<MCPTokenCreateResponse>("/mcp-tokens", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  revokeMcpToken: (tokenId: string) =>
    request<{ message: string }>(`/mcp-tokens/${tokenId}`, { method: "DELETE" }),

  // Shared Library, Contributors, Versions & Reports
  enrollCourse: (courseId: string) =>
    request<{ message: string }>(`/courses/${courseId}/enroll`, { method: "POST" }),
  listContributors: (courseId: string) =>
    request<CourseContributor[]>(`/courses/${courseId}/contributors`),
  addContributor: (
    courseId: string,
    payload: { email: string; permission_level: "uploader" | "editor" | "maintainer" },
  ) =>
    request<CourseContributor>(`/courses/${courseId}/contributors`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  removeContributor: (courseId: string, userId: string) =>
    request<{ message: string }>(`/courses/${courseId}/contributors/${userId}`, {
      method: "DELETE",
    }),
  listCourseVersions: (courseId: string) =>
    request<CourseVersion[]>(`/courses/${courseId}/versions`),
  createCourseVersion: (
    courseId: string,
    payload: { label: string; changelog?: string; publish_now: boolean },
  ) =>
    request<CourseVersion>(`/courses/${courseId}/versions`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  publishCourseVersion: (courseId: string, versionId: string) =>
    request<CourseVersion>(`/courses/${courseId}/versions/${versionId}/publish`, {
      method: "POST",
    }),
  listVerificationQueue: (courseId?: string) =>
    request<VerificationQueueItem[]>(
      courseId ? `/library/review-queue?course_id=${courseId}` : "/library/review-queue",
    ),
  reportDocument: (docId: string, payload: { reason: string; details?: string }) =>
    request<DocumentReport>(`/documents/${docId}/reports`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  listAdminReports: () => request<DocumentReport[]>("/admin/reports"),
  resolveAdminReport: (
    reportId: string,
    payload: { action: "dismiss" | "remove_document"; resolution_note?: string },
  ) =>
    request<DocumentReport>(`/admin/reports/${reportId}`, {
      method: "PATCH",
      body: JSON.stringify(payload),
    }),

  // Student Learning Progress & Private Notes
  getCourseProgress: (courseId: string) =>
    request<CourseLearningProgress>(`/courses/${courseId}/progress`),
  updateTopicProgress: (
    courseId: string,
    topicId: string,
    payload: {
      status?: TopicProgressStatus;
      difficulty?: TopicDifficulty;
      marked_for_revision?: boolean;
      confirm_explicit?: boolean;
    },
  ) =>
    request(`/courses/${courseId}/topics/${topicId}/progress`, {
      method: "PUT",
      body: JSON.stringify({ confirm_explicit: true, ...payload }),
    }),
  getNextLearningTopic: (courseId: string) =>
    request<NextTopicRecommendation>(`/courses/${courseId}/progress/next-topic`),
  listCourseNotes: (courseId: string) => request<StudentNote[]>(`/courses/${courseId}/notes`),
  createCourseNote: (
    courseId: string,
    payload: { topic_id?: string; title: string; content_md: string },
  ) =>
    request<StudentNote>(`/courses/${courseId}/notes`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  deleteCourseNote: (noteId: string) =>
    request<{ message: string }>(`/notes/${noteId}`, { method: "DELETE" }),

  // Portable Course Packages
  validateCoursePackage: (
    packageFile: File,
    opts?: { target_course_id?: string; create_course_if_missing?: boolean },
  ) => {
    const fd = new FormData();
    fd.append("package_file", packageFile);
    if (opts?.target_course_id) fd.append("target_course_id", opts.target_course_id);
    if (opts?.create_course_if_missing !== undefined) {
      fd.append("create_course_if_missing", String(opts.create_course_if_missing));
    }
    return request<import("@/types/api").PackageValidationResult>("/packages/validate", {
      method: "POST",
      body: fd,
    });
  },
  importCoursePackage: (
    packageFile: File,
    opts?: {
      target_course_id?: string;
      create_course_if_missing?: boolean;
      publish_now?: boolean;
      version_label?: string;
      changelog?: string;
    },
  ) => {
    const fd = new FormData();
    fd.append("package_file", packageFile);
    if (opts?.target_course_id) fd.append("target_course_id", opts.target_course_id);
    if (opts?.create_course_if_missing !== undefined) {
      fd.append("create_course_if_missing", String(opts.create_course_if_missing));
    }
    if (opts?.publish_now !== undefined) fd.append("publish_now", String(opts.publish_now));
    if (opts?.version_label) fd.append("version_label", opts.version_label);
    if (opts?.changelog) fd.append("changelog", opts.changelog);
    return request<import("@/types/api").PackageImportResult>("/packages/import", {
      method: "POST",
      body: fd,
    });
  },
};

async function localFetch<T>(baseUrl: string, path: string, options: RequestInit = {}): Promise<T> {
  const cleanBase = baseUrl.replace(/\/+$/, "");
  const headers = new Headers(options.headers || {});
  if (!(options.body instanceof FormData) && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }
  const resp = await fetch(`${cleanBase}${path}`, { ...options, headers });
  if (!resp.ok) {
    let payload: { error?: { code?: string; message?: string; suggested_action?: string } } = {};
    try {
      payload = await resp.json();
    } catch {
      payload = {};
    }
    throw new ApiError(
      resp.status,
      payload.error?.code || "SOURCE_UNAVAILABLE",
      payload.error?.message || `Local StudyOS runtime error (${resp.status})`,
    );
  }
  return (await resp.json()) as T;
}

export const localApi = {
  probeHealth: (baseUrl: string) =>
    localFetch<import("@/types/api").LocalHealth>(baseUrl, "/health"),
  getProfile: (baseUrl: string) =>
    localFetch<import("@/types/api").LocalStudentProfile>(baseUrl, "/local/profile"),
  saveProfile: (
    baseUrl: string,
    payload: Partial<import("@/types/api").LocalStudentProfile>,
  ) =>
    localFetch<import("@/types/api").LocalStudentProfile>(baseUrl, "/local/profile", {
      method: "PUT",
      body: JSON.stringify(payload),
    }),
  getCatalogTree: (baseUrl: string, catalogUrl?: string) => {
    const suffix = catalogUrl ? `?catalog_url=${encodeURIComponent(catalogUrl)}` : "";
    return localFetch<import("@/types/api").StudyOSCatalogTree>(
      baseUrl,
      `/local/catalog/tree${suffix}`,
    );
  },
  getCatalog: (
    baseUrl: string,
    params?: {
      catalog_url?: string;
      university_slug?: string;
      program_code?: string;
      branch_code?: string;
      academic_year_label?: string;
      semester_number?: number;
      query?: string;
      use_profile_defaults?: boolean;
    },
  ) => {
    const qs = new URLSearchParams();
    if (params?.catalog_url) qs.set("catalog_url", params.catalog_url);
    if (params?.university_slug) qs.set("university_slug", params.university_slug);
    if (params?.program_code) qs.set("program_code", params.program_code);
    if (params?.branch_code) qs.set("branch_code", params.branch_code);
    if (params?.academic_year_label) qs.set("academic_year_label", params.academic_year_label);
    if (params?.semester_number !== undefined) {
      qs.set("semester_number", String(params.semester_number));
    }
    if (params?.query) qs.set("query", params.query);
    if (params?.use_profile_defaults) qs.set("use_profile_defaults", "true");
    const suffix = qs.toString() ? `?${qs.toString()}` : "";
    return localFetch<import("@/types/api").LocalCatalogCourseStatus[]>(
      baseUrl,
      `/local/catalog${suffix}`,
    );
  },
  listInstalledPackages: (baseUrl: string) =>
    localFetch<import("@/types/api").InstalledSharedPackage[]>(baseUrl, "/local/packages"),
  importPackageFile: (baseUrl: string, file: File, selectForMcp = true) => {
    const fd = new FormData();
    fd.append("package_file", file);
    fd.append("select_for_mcp", String(selectForMcp));
    return localFetch<import("@/types/api").InstalledSharedPackage>(
      baseUrl,
      "/local/packages/import-file",
      { method: "POST", body: fd },
    );
  },
  listSelectedMcpCourses: (baseUrl: string) =>
    localFetch<import("@/types/api").SelectedMCPCourse[]>(baseUrl, "/local/mcp-courses"),
  addToMcp: (baseUrl: string, courseId: string, catalogUrl?: string) =>
    localFetch<import("@/types/api").AddToMCPResponse>(baseUrl, "/local/mcp-courses/add", {
      method: "POST",
      body: JSON.stringify({ course_id: courseId, catalog_url: catalogUrl || undefined }),
    }),
  downloadAllSelected: (baseUrl: string, courseIds: string[], catalogUrl?: string) =>
    localFetch<import("@/types/api").DownloadAllSelectedResponse>(
      baseUrl,
      "/local/mcp-courses/download-all",
      {
        method: "POST",
        body: JSON.stringify({ course_ids: courseIds, catalog_url: catalogUrl || undefined }),
      },
    ),
  removeFromMcp: (baseUrl: string, courseId: string, deletePackage = false) =>
    localFetch<{ removed: boolean; package_deleted: boolean }>(
      baseUrl,
      `/local/mcp-courses/${courseId}?delete_package=${deletePackage}`,
      { method: "DELETE" },
    ),
  getSyncStatus: (baseUrl: string) =>
    localFetch<import("@/types/api").PackageDownloadStatus[]>(baseUrl, "/local/sync-status"),
  checkUpdates: (baseUrl: string, catalogUrl?: string) => {
    const suffix = catalogUrl ? `?catalog_url=${encodeURIComponent(catalogUrl)}` : "";
    return localFetch<import("@/types/api").PackageUpdatesCheckResponse>(
      baseUrl,
      `/local/updates${suffix}`,
    );
  },
  upgradePackage: (baseUrl: string, courseId: string, catalogUrl?: string) => {
    const suffix = catalogUrl ? `?catalog_url=${encodeURIComponent(catalogUrl)}` : "";
    return localFetch<import("@/types/api").AddToMCPResponse>(
      baseUrl,
      `/local/updates/${courseId}${suffix}`,
      { method: "POST" },
    );
  },
  upgradeAllPackages: (baseUrl: string, catalogUrl?: string) => {
    const suffix = catalogUrl ? `?catalog_url=${encodeURIComponent(catalogUrl)}` : "";
    return localFetch<import("@/types/api").PackageUpgradeResponse>(
      baseUrl,
      `/local/updates/upgrade-all${suffix}`,
      { method: "POST" },
    );
  },
  rollbackPackage: (baseUrl: string, courseId: string) =>
    localFetch<import("@/types/api").InstalledSharedPackage>(
      baseUrl,
      `/local/packages/${courseId}/rollback`,
      { method: "POST" },
    ),
  listCourses: (baseUrl: string, params?: { query?: string; semester_number?: number }) => {
    const qs = new URLSearchParams();
    if (params?.query) qs.set("query", params.query);
    if (params?.semester_number !== undefined)
      qs.set("semester_number", String(params.semester_number));
    const suffix = qs.toString() ? `?${qs.toString()}` : "";
    return localFetch<import("@/types/api").LocalCourse[]>(baseUrl, `/local/courses${suffix}`);
  },
  listDocuments: (baseUrl: string, courseId?: string) => {
    const suffix = courseId ? `?course_id=${encodeURIComponent(courseId)}` : "";
    return localFetch<import("@/types/api").LocalDocumentItem[]>(
      baseUrl,
      `/local/documents${suffix}`,
    );
  },
  uploadDocument: (
    baseUrl: string,
    payload: {
      file: File;
      course_id?: string;
      course_code?: string;
      course_title?: string;
      content_type?: DocumentContentType;
      title?: string;
    },
  ) => {
    const fd = new FormData();
    fd.append("file", payload.file);
    if (payload.course_id) fd.append("course_id", payload.course_id);
    if (payload.course_code) fd.append("course_code", payload.course_code);
    if (payload.course_title) fd.append("course_title", payload.course_title);
    if (payload.content_type) fd.append("content_type", payload.content_type);
    if (payload.title) fd.append("title", payload.title);
    return localFetch<import("@/types/api").LocalDocumentItem>(baseUrl, "/local/documents", {
      method: "POST",
      body: fd,
    });
  },
  listNotes: (baseUrl: string, courseId?: string) => {
    const suffix = courseId ? `?course_id=${encodeURIComponent(courseId)}` : "";
    return localFetch<import("@/types/api").LocalNoteItem[]>(baseUrl, `/local/notes${suffix}`);
  },
  createNote: (
    baseUrl: string,
    payload: { course_id?: string; course_code?: string; title: string; content_md: string },
  ) =>
    localFetch<import("@/types/api").LocalNoteItem>(baseUrl, "/local/notes", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  deleteNote: (baseUrl: string, noteId: string) =>
    localFetch<{ deleted: boolean }>(baseUrl, `/local/notes/${noteId}`, { method: "DELETE" }),
  queryLocal: (
    baseUrl: string,
    payload: {
      query: string;
      course_id?: string;
      course_code?: string;
      top_k?: number;
      source?: import("@/types/api").KnowledgeSource;
    },
  ) =>
    localFetch<import("@/types/api").LocalQueryResponse>(baseUrl, "/local/query", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  contributorExportPackage: (
    baseUrl: string,
    payload: {
      files: File[];
      university_slug: string;
      university_name: string;
      program_code: string;
      program_name: string;
      branch_code?: string;
      branch_name?: string;
      academic_year_label: string;
      semester_number: number;
      course_code: string;
      course_title: string;
      course_version_label?: string;
      package_mode?: "processed" | "full";
      vector_encoding?: "float16" | "float32";
      contributor_name?: string;
      self_check_query?: string;
    },
  ) => {
    const fd = new FormData();
    payload.files.forEach((f) => fd.append("files", f));
    fd.append("university_slug", payload.university_slug);
    fd.append("university_name", payload.university_name);
    fd.append("program_code", payload.program_code);
    fd.append("program_name", payload.program_name);
    if (payload.branch_code) fd.append("branch_code", payload.branch_code);
    if (payload.branch_name) fd.append("branch_name", payload.branch_name);
    fd.append("academic_year_label", payload.academic_year_label);
    fd.append("semester_number", String(payload.semester_number));
    fd.append("course_code", payload.course_code);
    fd.append("course_title", payload.course_title);
    if (payload.course_version_label) {
      fd.append("course_version_label", payload.course_version_label);
    }
    if (payload.package_mode) fd.append("package_mode", payload.package_mode);
    if (payload.vector_encoding) fd.append("vector_encoding", payload.vector_encoding);
    if (payload.contributor_name) fd.append("contributor_name", payload.contributor_name);
    if (payload.self_check_query) fd.append("self_check_query", payload.self_check_query);
    return localFetch<import("@/types/api").ContributorExportResult>(
      baseUrl,
      "/local/contributor/export-package",
      { method: "POST", body: fd },
    );
  },
};
