import React, { useEffect, useState } from "react";
import { BookOpen, Plus, Search } from "lucide-react";
import { Link } from "react-router-dom";
import { api, ApiError } from "@/api/client";
import { useAuth } from "@/app/auth-context";
import { Alert } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input, Label, Select, Textarea } from "@/components/ui/input";
import type { AcademicProgram, Course, Semester } from "@/types/api";

export function CoursesPage() {
  const { hasAnyRole } = useAuth();
  const isAdmin = hasAnyRole("super_admin", "admin");

  const [courses, setCourses] = useState<Course[]>([]);
  const [programs, setPrograms] = useState<AcademicProgram[]>([]);
  const [semesters, setSemesters] = useState<Semester[]>([]);
  const [search, setSearch] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);

  const [code, setCode] = useState("");
  const [title, setTitle] = useState("");
  const [programId, setProgramId] = useState("");
  const [semesterId, setSemesterId] = useState("");
  const [accessPolicy, setAccessPolicy] = useState<
    "university_open" | "enrollment_required" | "invite_only"
  >("university_open");
  const [isPublished, setIsPublished] = useState(true);
  const [description, setDescription] = useState("");
  const [creating, setCreating] = useState(false);

  const loadData = async (q?: string) => {
    setLoading(true);
    try {
      const [c, p, s] = await Promise.all([
        api.listCourses(q ? { search: q } : undefined),
        api.listPrograms(),
        api.listSemesters(),
      ]);
      setCourses(c);
      setPrograms(p);
      setSemesters(s);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to load courses");
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    loadData();
  }, []);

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
        access_policy: accessPolicy,
        is_published: isPublished,
      });
      setCode("");
      setTitle("");
      setDescription("");
      await loadData(search);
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
          <h1 className="text-2xl font-semibold tracking-tight">Courses</h1>
          <p className="text-sm text-muted-foreground">
            Create university courses and manage their unit, topic, and prerequisite trees.
          </p>
        </div>
        <div className="flex items-center gap-2">
          <div className="relative">
            <Search className="h-4 w-4 absolute left-2.5 top-2.5 text-muted-foreground" />
            <Input
              className="pl-8 w-64"
              placeholder="Search code or title..."
              value={search}
              onChange={(e) => {
                setSearch(e.target.value);
                loadData(e.target.value);
              }}
            />
          </div>
        </div>
      </div>

      {error && <Alert variant="destructive">{error}</Alert>}

      {isAdmin && (
        <Card>
          <CardHeader>
            <CardTitle>Create New Course</CardTitle>
            <CardDescription>
              Example: CS301 — Automata Theory (B.Tech CSE · Semester 5)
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
                <Label>Program (Optional)</Label>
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
                <Label>Semester (Optional)</Label>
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
          <CardContent className="p-8 text-center text-sm text-muted-foreground">
            No courses found.
          </CardContent>
        </Card>
      ) : (
        <div className="grid gap-4 md:grid-cols-2 lg:grid-cols-3">
          {courses.map((course) => (
            <Link key={course.id} to={`/courses/${course.id}`}>
              <Card className="h-full hover:border-primary/60 transition-colors">
                <CardHeader>
                  <div className="flex items-center justify-between gap-2">
                    <Badge variant="secondary">{course.code}</Badge>
                    <Badge variant={course.is_published ? "success" : "warning"}>
                      {course.is_published ? "Published" : "Draft"}
                    </Badge>
                  </div>
                  <CardTitle className="pt-2 flex items-center gap-2">
                    <BookOpen className="h-4 w-4 text-primary shrink-0" />
                    <span className="truncate">{course.title}</span>
                  </CardTitle>
                  <CardDescription className="line-clamp-2">
                    {[course.program_name, course.semester_label].filter(Boolean).join(" · ") ||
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
                        await loadData(search);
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
