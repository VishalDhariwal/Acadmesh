import React, { useEffect, useState } from "react";
import { ArrowLeft, Search, Trash2 } from "lucide-react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { api, ApiError } from "@/api/client";
import { useAuth } from "@/app/auth-context";
import { useKnowledgeSource } from "@/app/knowledge-source-context";
import { CourseHierarchyEditor } from "@/components/academic/CourseHierarchyEditor";
import { CourseProgressPanel } from "@/components/academic/CourseProgressPanel";
import { Alert } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input, Select } from "@/components/ui/input";
import type {
  CourseContributor,
  CourseDetail,
  DocumentItem,
  RetrievalQueryResponse,
} from "@/types/api";

export function CourseDetailPage() {
  const { courseId } = useParams<{ courseId: string }>();
  const navigate = useNavigate();
  const { hasAnyRole } = useAuth();
  const { source, localGatewayUrl } = useKnowledgeSource();
  const isAdmin = hasAnyRole("super_admin", "admin");
  const canManage = hasAnyRole("super_admin", "admin", "contributor");

  const [course, setCourse] = useState<CourseDetail | null>(null);
  const [documents, setDocuments] = useState<DocumentItem[]>([]);
  const [contributors, setContributors] = useState<CourseContributor[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [queryText, setQueryText] = useState("");
  const [retrievalMode, setRetrievalMode] = useState<"hybrid" | "vector_only" | "fts_only">(
    "hybrid",
  );
  const [retrievalRes, setRetrievalRes] = useState<RetrievalQueryResponse | null>(null);
  const [searching, setSearching] = useState(false);

  const loadCourse = async () => {
    if (!courseId) return;
    try {
      const [data, docs] = await Promise.all([
        api.getCourseDetail(courseId),
        api.listCourseDocuments(courseId).catch(() => []),
      ]);
      setCourse(data);
      setDocuments(docs);
      if (canManage) {
        api
          .listContributors(courseId)
          .then(setContributors)
          .catch(() => setContributors([]));
      }
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to load course details");
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    loadCourse();
  }, [courseId]);

  const handleTogglePublish = async () => {
    if (!course) return;
    try {
      await api.updateCourse(course.id, { is_published: !course.is_published });
      await loadCourse();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to update course status");
    }
  };

  const handleDeleteCourse = async () => {
    if (!course) return;
    try {
      await api.deleteCourse(course.id);
      navigate("/courses");
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to delete course");
    }
  };

  const handleTestRetrieval = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!course || !queryText.trim()) return;
    setError(null);
    setSearching(true);
    try {
      const res = await api.queryRetrieval({
        course_id: course.id,
        query: queryText.trim(),
        mode: retrievalMode,
        source,
        local_gateway_url: source === "shared" ? undefined : localGatewayUrl,
        local_course_code: course.code,
        top_k: 5,
      });
      setRetrievalRes(res);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Retrieval query failed");
    } finally {
      setSearching(false);
    }
  };

  if (loading) return <p className="text-sm text-muted-foreground">Loading course...</p>;
  if (error && !course) return <Alert variant="destructive">{error}</Alert>;
  if (!course) return null;

  return (
    <div className="space-y-6">
      <div className="flex flex-col gap-3 sm:flex-row sm:items-start sm:justify-between">
        <div className="space-y-1">
          <Link
            to="/courses"
            className="inline-flex items-center gap-1 text-xs text-muted-foreground hover:text-foreground"
          >
            <ArrowLeft className="h-3.5 w-3.5" /> Back to Courses
          </Link>
          <div className="flex items-center gap-2.5 flex-wrap">
            <Badge variant="secondary">{course.code}</Badge>
            <h1 className="text-2xl font-semibold tracking-tight">{course.title}</h1>
            <Badge variant={course.is_published ? "success" : "warning"}>
              {course.is_published ? "Published" : "Draft"}
            </Badge>
          </div>
          <p className="text-sm text-muted-foreground">
            {[course.program_name, course.semester_label, course.access_policy]
              .filter(Boolean)
              .join(" · ")}
          </p>
        </div>

        {isAdmin && (
          <div className="flex items-center gap-2">
            <Link
              to={`/upload?courseId=${course.id}`}
              className="inline-flex items-center rounded-md bg-primary px-3 py-1.5 text-xs font-medium text-primary-foreground hover:bg-primary/90"
            >
              Upload Material
            </Link>
            <Button variant="outline" size="sm" onClick={handleTogglePublish}>
              {course.is_published ? "Unpublish" : "Publish Course"}
            </Button>
            <Button variant="destructive" size="sm" onClick={handleDeleteCourse}>
              <Trash2 className="h-3.5 w-3.5" /> Delete
            </Button>
          </div>
        )}
      </div>

      {error && <Alert variant="destructive">{error}</Alert>}

      <Card>
        <CardHeader>
          <CardTitle>Course Metadata &amp; Classification</CardTitle>
          <CardDescription>
            Academic structure, processing model, MCP availability, documents, and contributors
          </CardDescription>
        </CardHeader>
        <CardContent className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4 text-sm">
          <div>
            <p className="text-xs text-muted-foreground">University</p>
            <p className="font-medium">{course.university_name || "University Library"}</p>
          </div>
          <div>
            <p className="text-xs text-muted-foreground">Program &amp; Academic Year</p>
            <p className="font-medium">
              {[course.program_name || "Unassigned", course.academic_year_label]
                .filter(Boolean)
                .join(" · ")}
            </p>
          </div>
          <div>
            <p className="text-xs text-muted-foreground">Semester &amp; Session</p>
            <p className="font-medium">
              {[
                course.semester_label || "Unassigned",
                course.academic_session,
                course.section ? `Sec ${course.section}` : null,
              ]
                .filter(Boolean)
                .join(" · ")}
            </p>
          </div>
          <div>
            <p className="text-xs text-muted-foreground">Embedding Model &amp; MCP</p>
            <p className="font-medium">
              {course.embedding_model_name || "BAAI/bge-small-en-v1.5"} (
              {course.embedding_dimension || 384}d)
            </p>
            <Badge variant={course.mcp_available ? "success" : "secondary"} className="mt-1">
              {course.mcp_available ? "MCP Available (/mcp)" : "MCP Unavailable (Draft)"}
            </Badge>
          </div>

          <div className="sm:col-span-2 lg:col-span-4 border-t border-border pt-3 flex flex-wrap items-center justify-between gap-2 text-xs text-muted-foreground">
            <span>
              {course.unit_count} units · {course.topic_count} topics · {course.document_count}{" "}
              documents
            </span>
            {contributors.length > 0 && (
              <span>
                Contributors:{" "}
                <strong className="text-foreground">
                  {contributors.map((c) => `${c.full_name} (${c.permission_level})`).join(", ")}
                </strong>
              </span>
            )}
          </div>

          {documents.length > 0 && (
            <div className="sm:col-span-2 lg:col-span-4 border-t border-border pt-3 space-y-1.5">
              <p className="text-xs font-medium text-muted-foreground">
                Course Documents ({documents.length})
              </p>
              <div className="flex flex-wrap gap-2">
                {documents.map((doc) => (
                  <Badge key={doc.id} variant="outline" className="text-xs font-normal">
                    {doc.title} ({doc.content_type} · {doc.latest_job_status || doc.verification_status})
                  </Badge>
                ))}
              </div>
            </div>
          )}
        </CardContent>
      </Card>

      {course.description && (
        <Card>
          <CardHeader>
            <CardTitle>Course Description</CardTitle>
          </CardHeader>
          <CardContent className="text-sm text-muted-foreground">{course.description}</CardContent>
        </Card>
      )}

      <Card>
        <CardHeader>
          <CardTitle>Hybrid Retrieval Inspector</CardTitle>
          <CardDescription>
            Test semantic vector + PostgreSQL FTS + RRF ranking and strict citations against indexed materials
          </CardDescription>
        </CardHeader>
        <CardContent className="space-y-4">
          <form onSubmit={handleTestRetrieval} className="flex flex-col sm:flex-row gap-2">
            <Input
              placeholder="e.g. Explain DFA minimization using my professor's notes"
              value={queryText}
              onChange={(e) => setQueryText(e.target.value)}
            />
            <Select
              className="sm:w-40"
              value={retrievalMode}
              onChange={(e) =>
                setRetrievalMode(e.target.value as "hybrid" | "vector_only" | "fts_only")
              }
            >
              <option value="hybrid">Hybrid (RRF)</option>
              <option value="vector_only">Vector Only</option>
              <option value="fts_only">FTS Only</option>
            </Select>
            <Button type="submit" disabled={searching || !queryText.trim()}>
              <Search className="h-4 w-4" />
              {searching ? "Searching..." : "Query"}
            </Button>
          </form>

          {retrievalRes && (
            <div className="space-y-3">
              <div className="flex flex-wrap items-center gap-2 text-xs">
                <Badge variant="secondary">Intent: {retrievalRes.detected_intent}</Badge>
                <Badge variant="outline">
                  Sources Searched:{" "}
                  {(retrievalRes.sources_searched || [retrievalRes.source || source]).join(" + ")}
                </Badge>
                <Badge variant="outline">Returned: {retrievalRes.total_returned}</Badge>
                <Badge variant="outline">Total: {retrievalRes.timing.total_ms} ms</Badge>
                {retrievalRes.timing.cache_hit && <Badge variant="success">Embedding Cached</Badge>}
              </div>
              {retrievalRes.results.length === 0 ? (
                <p className="text-sm text-muted-foreground">
                  No matching chunks found in approved documents for this course.
                </p>
              ) : (
                retrievalRes.results.map((item) => {
                  const isLocal =
                    item.knowledge_source === "local" || item.citation.knowledge_source === "local";
                  return (
                    <div
                      key={item.chunk_id}
                      className="rounded-md border border-border p-3 space-y-2"
                    >
                      <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
                        <div className="flex flex-wrap items-center gap-1.5">
                          <Badge variant={isLocal ? "warning" : "success"}>
                            {isLocal
                              ? "Personal Local (Private)"
                              : item.citation.contributor_name
                                ? `Shared University · ${item.citation.contributor_name}`
                                : "Shared University Library"}
                          </Badge>
                          <Badge variant="secondary">{item.citation.document_title}</Badge>
                          {item.citation.slide_number && (
                            <Badge variant="outline">Slide {item.citation.slide_number}</Badge>
                          )}
                          {item.citation.page_number && (
                            <Badge variant="outline">Page {item.citation.page_number}</Badge>
                          )}
                          <Badge variant="outline">{item.pedagogical_type}</Badge>
                          {item.citation.unit && (
                            <Badge variant="outline">
                              Unit {item.citation.unit.unit_number ?? ""}: {item.citation.unit.title}
                            </Badge>
                          )}
                        </div>
                        <span className="text-muted-foreground">
                          Score {item.scores.final_score.toFixed(4)}
                        </span>
                      </div>
                      <p className="text-xs whitespace-pre-wrap leading-relaxed">{item.text}</p>
                    </div>
                  );
                })
              )}
            </div>
          )}
        </CardContent>
      </Card>

      <CourseProgressPanel courseId={course.id} />

      <CourseHierarchyEditor course={course} canManage={canManage} onRefresh={loadCourse} />
    </div>
  );
}
