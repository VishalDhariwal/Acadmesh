import React, { useEffect, useState } from "react";
import { BookOpen, Filter, Plus, Search } from "lucide-react";
import { Link } from "react-router-dom";
import { api, ApiError } from "@/api/client";
import { useAuth } from "@/app/auth-context";
import { Alert } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input, Label, Select, Textarea } from "@/components/ui/input";
import type {
  AcademicProgram,
  AcademicYear,
  Course,
  CourseDiscoveryScope,
  Semester,
  University,
} from "@/types/api";

const SCOPE_OPTIONS: Array<{ value: CourseDiscoveryScope; label: string }> = [
  { value: "my_semester", label: "My Semester" },
  { value: "my_academic_year", label: "My Academic Year" },
  { value: "all_semesters", label: "All Semesters" },
];

export function CoursesPage() {
  const { user, hasAnyRole } = useAuth();
  const isAdmin = hasAnyRole("super_admin", "admin");
  const hasStudentProfile = Boolean(user?.program_id || user?.current_semester_number);

  const [courses, setCourses] = useState<Course[]>([]);
  const [university, setUniversity] = useState<University | null>(null);
  const [programs, setPrograms] = useState<AcademicProgram[]>([]);
  const [academicYears, setAcademicYears] = useState<AcademicYear[]>([]);
  const [semesters, setSemesters] = useState<Semester[]>([]);

  const [scope, setScope] = useState<CourseDiscoveryScope>(
    hasStudentProfile || !isAdmin ? "my_semester" : "all_semesters",
  );
  const [filterProgramId, setFilterProgramId] = useState("");
  const [filterYearId, setFilterYearId] = useState("");
  const [filterSemNumber, setFilterSemNumber] = useState("");
  const [filterSession, setFilterSession] = useState("");
  const [search, setSearch] = useState("");

  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);

  const [code, setCode] = useState("");
  const [title, setTitle] = useState("");
  const [programId, setProgramId] = useState("");
  const [semesterId, setSemesterId] = useState("");
  const [academicSession, setAcademicSession] = useState("");
  const [section, setSection] = useState("");
  const [accessPolicy, setAccessPolicy] = useState<
    "university_open" | "enrollment_required" | "invite_only"
  >("university_open");
  const [isPublished, setIsPublished] = useState(true);
  const [description, setDescription] = useState("");
  const [creating, setCreating] = useState(false);

  const fetchFilteredCourses = async (overrides?: {
    scope?: CourseDiscoveryScope;
    programId?: string;
    yearId?: string;
    semNumber?: string;
    session?: string;
    search?: string;
  }) => {
    setLoading(true);
    const activeScope = overrides?.scope ?? scope;
    const pId = overrides?.programId ?? filterProgramId;
    const yId = overrides?.yearId ?? filterYearId;
    const sNum = overrides?.semNumber ?? filterSemNumber;
    const sess = overrides?.session ?? filterSession;
    const q = overrides?.search ?? search;

    try {
      const semNumParsed = sNum.trim() ? Number(sNum) : undefined;
      const list = await api.listCourses({
        scope: activeScope,
        program_id: pId || undefined,
        academic_year_id: yId || undefined,
        semester_number: semNumParsed && !Number.isNaN(semNumParsed) ? semNumParsed : undefined,
        academic_session: sess.trim() || undefined,
        search: q.trim() || undefined,
      });
      setCourses(list);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to load courses");
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    Promise.all([
      api.getUniversity(),
      api.listPrograms(),
      api.listAcademicYears(),
      api.listSemesters(),
    ])
      .then(([u, p, y, s]) => {
        setUniversity(u);
        setPrograms(p);
        setAcademicYears(y);
        setSemesters(s);
      })
      .catch((err) => setError(err instanceof ApiError ? err.message : "Failed to load hierarchy"));
  }, []);

  useEffect(() => {
    fetchFilteredCourses();
  }, [scope, filterProgramId, filterYearId, filterSemNumber]);

  const handleCreate = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    setCreating(true);
    try {
      await api.createCourse({
        code,
        title,
        description: description || undefined,
        program_id: programId || null,
        semester_id: semesterId || null,
        academic_session: academicSession.trim() || null,
        section: section.trim() || null,
        access_policy: accessPolicy,
        is_published: isPublished,
      });
      setCode("");
      setTitle("");
      setDescription("");
      setAcademicSession("");
      setSection("");
      await fetchFilteredCourses();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to create course");
    } finally {
      setCreating(false);
    }
  };

  return (
    <div className="space-y-6">
      <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
        <div>
          <h1 className="text-2xl font-semibold tracking-tight">Course Library</h1>
          <p className="text-sm text-muted-foreground">
            {university ? `${university.name} · ` : ""}Discover verified academic courses filtered by
            your semester or browse across all semesters.
          </p>
        </div>

        <div className="inline-flex rounded-md border border-border bg-card p-1 gap-1">
          {SCOPE_OPTIONS.map((opt) => (
            <Button
              key={opt.value}
              type="button"
              size="sm"
              variant={scope === opt.value ? "default" : "ghost"}
              onClick={() => setScope(opt.value)}
            >
              {opt.label}
            </Button>
          ))}
        </div>
      </div>

      {!hasStudentProfile && !isAdmin && (
        <Alert>
          <span>
            Configure your program, admission batch, and current semester in{" "}
            <Link to="/profile" className="underline font-medium">
              Academic Profile
            </Link>{" "}
            so &ldquo;My Semester&rdquo; automatically prioritizes your courses.
          </span>
        </Alert>
      )}

      <Card>
        <CardContent className="pt-4">
          <div className="grid gap-3 md:grid-cols-5 items-end">
            <div className="space-y-1">
              <Label className="text-xs flex items-center gap-1">
                <Filter className="h-3 w-3" /> Program
              </Label>
              <Select
                value={filterProgramId}
                onChange={(e) => setFilterProgramId(e.target.value)}
              >
                <option value="">
                  {scope === "all_semesters" ? "All Programs" : "My Profile Program"}
                </option>
                {programs.map((p) => (
                  <option key={p.id} value={p.id}>
                    {p.code} — {p.name}
                  </option>
                ))}
              </Select>
            </div>

            <div className="space-y-1">
              <Label className="text-xs">Academic Year</Label>
              <Select value={filterYearId} onChange={(e) => setFilterYearId(e.target.value)}>
                <option value="">
                  {scope === "all_semesters" ? "All Years" : "Profile Session Year"}
                </option>
                {academicYears.map((y) => (
                  <option key={y.id} value={y.id}>
                    {y.label}
                  </option>
                ))}
              </Select>
            </div>

            <div className="space-y-1">
              <Label className="text-xs">Semester #</Label>
              <Select
                value={filterSemNumber}
                onChange={(e) => setFilterSemNumber(e.target.value)}
              >
                <option value="">
                  {scope === "my_semester" && user?.current_semester_number
                    ? `My Sem (${user.current_semester_number})`
                    : "Any Semester"}
                </option>
                {[1, 2, 3, 4, 5, 6, 7, 8].map((n) => (
                  <option key={n} value={String(n)}>
                    Semester {n}
                  </option>
                ))}
              </Select>
            </div>

            <div className="space-y-1">
              <Label className="text-xs">Academic Session</Label>
              <Input
                placeholder="e.g. Monsoon 2026"
                value={filterSession}
                onChange={(e) => setFilterSession(e.target.value)}
                onBlur={() => fetchFilteredCourses()}
              />
            </div>

            <div className="space-y-1">
              <Label className="text-xs">Search Course</Label>
              <div className="relative">
                <Search className="h-4 w-4 absolute left-2.5 top-2.5 text-muted-foreground" />
                <Input
                  className="pl-8"
                  placeholder="Code or title..."
                  value={search}
                  onChange={(e) => {
                    setSearch(e.target.value);
                    fetchFilteredCourses({ search: e.target.value });
                  }}
                />
              </div>
            </div>
          </div>
        </CardContent>
      </Card>

      {error && <Alert variant="destructive">{error}</Alert>}

      {isAdmin && (
        <Card>
          <CardHeader>
            <CardTitle>Create New Course</CardTitle>
            <CardDescription>
              Example: CS301 — Automata Theory (B.Tech CSE · Semester 5 · Monsoon 2026)
            </CardDescription>
          </CardHeader>
          <CardContent>
            <form onSubmit={handleCreate} className="grid gap-4 md:grid-cols-3">
              <div className="space-y-1.5">
                <Label htmlFor="courseCode">Course Code</Label>
                <Input
                  id="courseCode"
                  required
                  placeholder="CS301"
                  value={code}
                  onChange={(e) => setCode(e.target.value)}
                />
              </div>
              <div className="space-y-1.5 md:col-span-2">
                <Label htmlFor="courseTitle">Course Title</Label>
                <Input
                  id="courseTitle"
                  required
                  placeholder="Automata Theory"
                  value={title}
                  onChange={(e) => setTitle(e.target.value)}
                />
              </div>
              <div className="space-y-1.5">
                <Label>Program</Label>
                <Select value={programId} onChange={(e) => setProgramId(e.target.value)}>
                  <option value="">All / Unassigned</option>
                  {programs.map((p) => (
                    <option key={p.id} value={p.id}>
                      {p.code} — {p.name}
                    </option>
                  ))}
                </Select>
              </div>
              <div className="space-y-1.5">
                <Label>Semester</Label>
                <Select value={semesterId} onChange={(e) => setSemesterId(e.target.value)}>
                  <option value="">Unassigned</option>
                  {semesters
                    .filter((s) => !programId || s.program_id === programId)
                    .map((s) => (
                      <option key={s.id} value={s.id}>
                        {s.label}
                      </option>
                    ))}
                </Select>
              </div>
              <div className="space-y-1.5">
                <Label>Academic Session</Label>
                <Input
                  placeholder="Monsoon 2026"
                  value={academicSession}
                  onChange={(e) => setAcademicSession(e.target.value)}
                />
              </div>
              <div className="space-y-1.5">
                <Label>Section (Optional)</Label>
                <Input
                  placeholder="CSE-A"
                  value={section}
                  onChange={(e) => setSection(e.target.value)}
                />
              </div>
              <div className="space-y-1.5">
                <Label>Access Policy</Label>
                <Select
                  value={accessPolicy}
                  onChange={(e) =>
                    setAccessPolicy(
                      e.target.value as "university_open" | "enrollment_required" | "invite_only",
                    )
                  }
                >
                  <option value="university_open">University Open</option>
                  <option value="enrollment_required">Enrollment Required</option>
                  <option value="invite_only">Invite Only</option>
                </Select>
              </div>
              <div className="space-y-1.5 md:col-span-3">
                <Label>Description</Label>
                <Textarea
                  placeholder="Formal languages, DFA/NFA, Context-Free Grammars, Pushdown Automata, Turing Machines..."
                  value={description}
                  onChange={(e) => setDescription(e.target.value)}
                />
              </div>
              <div className="md:col-span-3 flex items-center justify-between">
                <label className="flex items-center gap-2 text-sm">
                  <input
                    type="checkbox"
                    checked={isPublished}
                    onChange={(e) => setIsPublished(e.target.checked)}
                  />
                  Publish course immediately to university library
                </label>
                <Button type="submit" disabled={creating}>
                  <Plus className="h-4 w-4" />
                  {creating ? "Creating..." : "Create Course"}
                </Button>
              </div>
            </form>
          </CardContent>
        </Card>
      )}

      {loading ? (
        <p className="text-sm text-muted-foreground">Loading courses...</p>
      ) : courses.length === 0 ? (
        <Card>
          <CardContent className="p-8 text-center text-sm text-muted-foreground space-y-2">
            <p>No courses match the active academic filter.</p>
            {scope !== "all_semesters" && (
              <Button variant="outline" size="sm" onClick={() => setScope("all_semesters")}>
                Browse All Semesters
              </Button>
            )}
          </CardContent>
        </Card>
      ) : (
        <div className="grid gap-4 md:grid-cols-2 lg:grid-cols-3">
          {courses.map((course) => (
            <Link key={course.id} to={`/courses/${course.id}`}>
              <Card className="h-full hover:border-primary/60 transition-colors">
                <CardHeader>
                  <div className="flex items-center justify-between gap-2">
                    <div className="flex items-center gap-1.5 flex-wrap">
                      <Badge variant="secondary">{course.code}</Badge>
                      {course.academic_session && (
                        <Badge variant="outline">{course.academic_session}</Badge>
                      )}
                    </div>
                    <Badge variant={course.is_published ? "success" : "warning"}>
                      {course.is_published ? "Published" : "Draft"}
                    </Badge>
                  </div>
                  <CardTitle className="pt-2 flex items-center gap-2">
                    <BookOpen className="h-4 w-4 text-primary shrink-0" />
                    <span className="truncate">{course.title}</span>
                  </CardTitle>
                  <CardDescription className="line-clamp-2">
                    {[
                      course.program_name,
                      course.academic_year_label,
                      course.semester_label,
                      course.section,
                    ]
                      .filter(Boolean)
                      .join(" · ") ||
                      course.description ||
                      "University shared course"}
                  </CardDescription>
                </CardHeader>
                <CardContent className="flex items-center justify-between text-xs text-muted-foreground border-t border-border/60 pt-3">
                  <span>{course.unit_count} units</span>
                  <span>{course.topic_count} topics</span>
                  <span>{course.document_count} docs</span>
                  {course.access_policy === "enrollment_required" && !course.is_enrolled && (
                    <Button
                      size="sm"
                      variant="outline"
                      onClick={async (e) => {
                        e.preventDefault();
                        await api.enrollCourse(course.id);
                        await fetchFilteredCourses();
                      }}
                    >
                      Enroll
                    </Button>
                  )}
                </CardContent>
              </Card>
            </Link>
          ))}
        </div>
      )}
    </div>
  );
}
