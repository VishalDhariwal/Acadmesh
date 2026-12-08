import { useEffect, useState } from "react";
import { AlertTriangle, BookOpen, Database, FileText, Users } from "lucide-react";
import { Link } from "react-router-dom";
import { api, ApiError } from "@/api/client";
import { useAuth } from "@/app/auth-context";
import { Alert } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import type { Course, DashboardSummary } from "@/types/api";

export function DashboardPage() {
  const { hasAnyRole } = useAuth();
  const isStaff = hasAnyRole("super_admin", "admin", "contributor");
  const [summary, setSummary] = useState<DashboardSummary | null>(null);
  const [courses, setCourses] = useState<Course[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    setLoading(true);
    if (isStaff) {
      api
        .getDashboardSummary()
        .then(setSummary)
        .catch((err) => setError(err instanceof ApiError ? err.message : "Failed to load dashboard"))
        .finally(() => setLoading(false));
    } else {
      api
        .listCourses()
        .then(setCourses)
        .catch((err) => setError(err instanceof ApiError ? err.message : "Failed to load courses"))
        .finally(() => setLoading(false));
    }
  }, [isStaff]);

  if (loading) {
    return <p className="text-sm text-muted-foreground">Loading dashboard...</p>;
  }

  if (error) {
    return <Alert variant="destructive">{error}</Alert>;
  }

  if (!isStaff) {
    return (
      <div className="space-y-6">
        <div>
          <h1 className="text-2xl font-semibold tracking-tight">Student Workspace</h1>
          <p className="text-sm text-muted-foreground">
            Browse published university courses and connect your AI client once MCP endpoints are active in Phase 4.
          </p>
        </div>
        <div className="grid gap-4 md:grid-cols-2 lg:grid-cols-3">
          {courses.length === 0 ? (
            <Card className="col-span-full">
              <CardContent className="p-6 text-sm text-muted-foreground">
                No published courses available yet.
              </CardContent>
            </Card>
          ) : (
            courses.map((c) => (
              <Link key={c.id} to={`/courses/${c.id}`}>
                <Card className="hover:border-primary/50 transition-colors h-full">
                  <CardHeader>
                    <div className="flex items-center justify-between">
                      <Badge variant="secondary">{c.code}</Badge>
                      <Badge variant="success">Published</Badge>
                    </div>
                    <CardTitle className="pt-2">{c.title}</CardTitle>
                    <CardDescription>{c.program_name || "University Course"}</CardDescription>
                  </CardHeader>
                  <CardContent className="text-xs text-muted-foreground flex gap-4">
                    <span>{c.unit_count} units</span>
                    <span>{c.topic_count} topics</span>
                    <span>{c.document_count} documents</span>
                  </CardContent>
                </Card>
              </Link>
            ))
          )}
        </div>
      </div>
    );
  }

  if (!summary) return null;

  const stats = [
    {
      label: "Total Courses",
      value: summary.total_courses,
      sub: `${summary.published_courses} published`,
      icon: BookOpen,
    },
    {
      label: "Indexed Documents",
      value: summary.total_indexed_documents,
      sub: `${summary.total_units} units · ${summary.total_topics} topics`,
      icon: FileText,
    },
    {
      label: "Processed Chunks",
      value: summary.total_processed_chunks,
      sub: "pgvector + FTS ready",
      icon: Database,
    },
    {
      label: "Active Students",
      value: summary.active_students,
      sub: `${summary.failed_jobs_count} failed jobs`,
      icon: Users,
    },
  ];

  return (
    <div className="space-y-6">
      <div className="flex items-center justify-between">
        <div>
          <h1 className="text-2xl font-semibold tracking-tight">StudyOS Operations Dashboard</h1>
          <p className="text-sm text-muted-foreground">
            Overview of university courses, academic hierarchy, indexed materials, and ingestion health.
          </p>
        </div>
        <Link
          to="/courses"
          className="inline-flex items-center rounded-md bg-primary px-4 py-2 text-sm font-medium text-primary-foreground hover:bg-primary/90"
        >
          Manage Courses
        </Link>
      </div>

      <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
        {stats.map((s) => {
          const Icon = s.icon;
          return (
            <Card key={s.label}>
              <CardHeader className="flex flex-row items-center justify-between pb-2">
                <CardDescription className="text-xs font-medium">{s.label}</CardDescription>
                <Icon className="h-4 w-4 text-muted-foreground" />
              </CardHeader>
              <CardContent>
                <div className="text-2xl font-bold">{s.value}</div>
                <p className="text-xs text-muted-foreground mt-1">{s.sub}</p>
              </CardContent>
            </Card>
          );
        })}
      </div>

      <div className="grid gap-6 lg:grid-cols-2">
        <Card>
          <CardHeader>
            <CardTitle>Course Processing & Structure Status</CardTitle>
            <CardDescription>Curriculum coverage and indexed chunk counts per course</CardDescription>
          </CardHeader>
          <CardContent>
            {summary.course_statuses.length === 0 ? (
              <p className="text-sm text-muted-foreground">
                No courses created yet. Create your first course (e.g., Automata Theory) under Courses.
              </p>
            ) : (
              <div className="overflow-x-auto">
                <table className="w-full text-sm">
                  <thead>
                    <tr className="border-b border-border text-left text-xs text-muted-foreground">
                      <th className="py-2 pr-3">Course</th>
                      <th className="py-2 pr-3">Status</th>
                      <th className="py-2 pr-3 text-right">Units</th>
                      <th className="py-2 pr-3 text-right">Topics</th>
                      <th className="py-2 text-right">Chunks</th>
                    </tr>
                  </thead>
                  <tbody>
                    {summary.course_statuses.map((c) => (
                      <tr key={c.course_id} className="border-b border-border/60 last:border-0">
                        <td className="py-2.5 pr-3">
                          <Link
                            to={`/courses/${c.course_id}`}
                            className="font-medium hover:underline text-primary"
                          >
                            {c.code} — {c.title}
                          </Link>
                        </td>
                        <td className="py-2.5 pr-3">
                          <Badge variant={c.is_published ? "success" : "secondary"}>
                            {c.is_published ? "Published" : "Draft"}
                          </Badge>
                        </td>
                        <td className="py-2.5 pr-3 text-right">{c.unit_count}</td>
                        <td className="py-2.5 pr-3 text-right">{c.topic_count}</td>
                        <td className="py-2.5 text-right">{c.chunk_count}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </CardContent>
        </Card>

        <div className="space-y-6">
          <Card>
            <CardHeader>
              <CardTitle>Recent Uploads</CardTitle>
              <CardDescription>Activated in Phase 2 when document ingestion runs</CardDescription>
            </CardHeader>
            <CardContent>
              {summary.recent_uploads.length === 0 ? (
                <p className="text-sm text-muted-foreground">No documents uploaded yet.</p>
              ) : (
                <ul className="space-y-2 text-sm">
                  {summary.recent_uploads.map((u) => (
                    <li key={u.document_id} className="flex items-center justify-between">
                      <span className="truncate font-medium">{u.title}</span>
                      <Badge variant="outline">{u.verification_status}</Badge>
                    </li>
                  ))}
                </ul>
              )}
            </CardContent>
          </Card>

          <Card>
            <CardHeader>
              <div className="flex items-center gap-2">
                <AlertTriangle className="h-4 w-4 text-amber-600" />
                <CardTitle>Failed Processing Jobs</CardTitle>
              </div>
            </CardHeader>
            <CardContent>
              {summary.failed_jobs.length === 0 ? (
                <p className="text-sm text-muted-foreground">No failed ingestion jobs.</p>
              ) : (
                <ul className="space-y-2 text-sm">
                  {summary.failed_jobs.map((j) => (
                    <li key={j.job_id} className="text-red-700">
                      {j.document_title}: {j.error_message || j.error_stage}
                    </li>
                  ))}
                </ul>
              )}
            </CardContent>
          </Card>
        </div>
      </div>
    </div>
  );
}
