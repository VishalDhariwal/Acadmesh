import type {
  AcademicProgram,
  AcademicYear,
  Course,
  CourseDetail,
  CourseUnit,
  DashboardSummary,
  Semester,
  StudentSummary,
  Subtopic,
  SystemSettings,
  TokenPairResponse,
  Topic,
  TopicPrerequisite,
  University,
  User,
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
  }) =>
    request<TokenPairResponse>("/auth/register", {
      method: "POST",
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
  listCourses: (params?: { program_id?: string; semester_id?: string; search?: string }) => {
    const qs = new URLSearchParams();
    if (params?.program_id) qs.set("program_id", params.program_id);
    if (params?.semester_id) qs.set("semester_id", params.semester_id);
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
};
