import { useEffect, useState } from "react";
import { Download, Eye, Flag, RefreshCw, Trash2 } from "lucide-react";
import { Link } from "react-router-dom";
import { api, ApiError } from "@/api/client";
import { useAuth } from "@/app/auth-context";
import { Alert } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Label, Select } from "@/components/ui/input";
import type {
  Course,
  CourseDetail,
  DocumentChunk,
  DocumentDetail,
  DocumentItem,
} from "@/types/api";

export function DocumentLibraryPage() {
  const { hasAnyRole } = useAuth();
  const canManage = hasAnyRole("super_admin", "admin", "contributor");
  const isAdmin = hasAnyRole("super_admin", "admin");

  const [courses, setCourses] = useState<Course[]>([]);
  const [courseId, setCourseId] = useState("");
  const [courseDetail, setCourseDetail] = useState<CourseDetail | null>(null);
  const [documents, setDocuments] = useState<DocumentItem[]>([]);
  const [selectedDoc, setSelectedDoc] = useState<DocumentDetail | null>(null);
  const [chunks, setChunks] = useState<DocumentChunk[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);

  useEffect(() => {
    api
      .listCourses({ scope: "all_semesters" })
      .then((list) => {
        setCourses(list);
        if (list[0]) setCourseId(list[0].id);
      })
      .catch((err) => setError(err instanceof ApiError ? err.message : "Failed to load courses"));
  }, []);

  const loadDocuments = async (cid = courseId) => {
    if (!cid) return;
    setLoading(true);
    setError(null);
    try {
      const [docs, detail] = await Promise.all([
        api.listCourseDocuments(cid),
        api.getCourseDetail(cid),
      ]);
      setDocuments(docs);
      setCourseDetail(detail);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to load documents");
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    loadDocuments(courseId);
    setSelectedDoc(null);
    setChunks([]);
  }, [courseId]);

  const handleInspectDocument = async (docId: string) => {
    setError(null);
    try {
      const detail = await api.getDocumentDetail(docId);
      setSelectedDoc(detail);
      if (canManage) {
        const chunkList = await api.listDocumentChunks(docId);
        setChunks(chunkList);
      }
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to inspect document");
    }
  };

  const handleDownload = async (doc: DocumentItem) => {
    try {
      const blob = await api.downloadDocumentBlob(doc.id);
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = doc.original_filename;
      a.click();
      URL.revokeObjectURL(url);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Download failed");
    }
  };

  const units = courseDetail?.units || [];
  const allTopics = units.flatMap((u) => u.topics);

  return (
    <div className="space-y-6">
      <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
        <div>
          <h1 className="text-2xl font-semibold tracking-tight">Document Library</h1>
          <p className="text-sm text-muted-foreground">
            Browse course materials, inspect extracted chunks & diagrams, and override academic tags.
          </p>
        </div>
        {canManage && (
          <Link
            to={courseId ? `/upload?courseId=${courseId}` : "/upload"}
            className="inline-flex items-center rounded-md bg-primary px-4 py-2 text-sm font-medium text-primary-foreground hover:bg-primary/90"
          >
            Upload Document
          </Link>
        )}
      </div>

      {error && <Alert variant="destructive">{error}</Alert>}

      <Card>
        <CardHeader>
          <CardTitle>Course Filter</CardTitle>
        </CardHeader>
        <CardContent>
          <div className="max-w-md space-y-1.5">
            <Label>Course</Label>
            <Select value={courseId} onChange={(e) => setCourseId(e.target.value)}>
              <option value="">Select course...</option>
              {courses.map((c) => (
                <option key={c.id} value={c.id}>
                  {c.code} — {c.title}
                </option>
              ))}
            </Select>
          </div>
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle>Course Materials ({documents.length})</CardTitle>
          <CardDescription>Click Inspect to review extracted chunks, visual assets, and citations</CardDescription>
        </CardHeader>
        <CardContent>
          {loading ? (
            <p className="text-sm text-muted-foreground">Loading documents...</p>
          ) : documents.length === 0 ? (
            <p className="text-sm text-muted-foreground">No documents uploaded for this course yet.</p>
          ) : (
            <div className="overflow-x-auto">
              <table className="w-full text-sm">
                <thead>
                  <tr className="border-b border-border text-left text-xs text-muted-foreground">
                    <th className="py-2 pr-3">Title &amp; Classification</th>
                    <th className="py-2 pr-3">Type</th>
                    <th className="py-2 pr-3">Ingestion</th>
                    <th className="py-2 pr-3">Verification</th>
                    <th className="py-2 pr-3 text-right">Chunks</th>
                    <th className="py-2 pr-3 text-right">Assets</th>
                    <th className="py-2 text-right">Actions</th>
                  </tr>
                </thead>
                <tbody>
                  {documents.map((d) => (
                    <tr key={d.id} className="border-b border-border/60 last:border-0">
                      <td className="py-2.5 pr-3">
                        <div className="font-medium">{d.title}</div>
                        <div className="text-xs text-muted-foreground">
                          {d.original_filename} · {(d.file_size_bytes / 1024).toFixed(1)} KB
                          {d.instructor_name ? ` · ${d.instructor_name}` : ""}
                        </div>
                        {(d.program_name || d.semester_label || d.academic_session) && (
                          <div className="text-[11px] text-muted-foreground mt-0.5">
                            {[
                              d.course_code,
                              d.program_name,
                              d.academic_year_label,
                              d.semester_label,
                              d.academic_session,
                            ]
                              .filter(Boolean)
                              .join(" · ")}
                          </div>
                        )}
                      </td>
                      <td className="py-2.5 pr-3">
                        <Badge variant="outline">{d.content_type}</Badge>
                      </td>
                      <td className="py-2.5 pr-3">
                        <Badge
                          variant={
                            d.latest_job_status === "completed"
                              ? "success"
                              : d.latest_job_status === "failed"
                                ? "destructive"
                                : "warning"
                          }
                        >
                          {d.latest_job_status || "unknown"}
                        </Badge>
                      </td>
                      <td className="py-2.5 pr-3">
                        <Badge variant={d.verification_status === "approved" ? "success" : "secondary"}>
                          {d.verification_status}
                        </Badge>
                      </td>
                      <td className="py-2.5 pr-3 text-right">{d.chunk_count}</td>
                      <td className="py-2.5 pr-3 text-right">{d.asset_count}</td>
                      <td className="py-2.5 text-right whitespace-nowrap space-x-1">
                        <Button variant="outline" size="sm" onClick={() => handleInspectDocument(d.id)}>
                          <Eye className="h-3.5 w-3.5" /> Inspect
                        </Button>
                        <Button variant="ghost" size="icon" onClick={() => handleDownload(d)} title="Download">
                          <Download className="h-4 w-4" />
                        </Button>
                        <Button
                          variant="ghost"
                          size="icon"
                          title="Report document"
                          onClick={async () => {
                            await api.reportDocument(d.id, {
                              reason: "Inaccurate or unauthorized material",
                            });
                            await loadDocuments();
                          }}
                        >
                          <Flag className="h-4 w-4 text-amber-600" />
                        </Button>
                        {canManage && (
                          <>
                            <Button
                              variant="ghost"
                              size="icon"
                              title="Reprocess"
                              onClick={async () => {
                                await api.reprocessDocument(d.id);
                                await loadDocuments();
                              }}
                            >
                              <RefreshCw className="h-4 w-4" />
                            </Button>
                            <Button
                              variant="ghost"
                              size="icon"
                              title="Delete"
                              onClick={async () => {
                                await api.deleteDocument(d.id);
                                if (selectedDoc?.id === d.id) setSelectedDoc(null);
                                await loadDocuments();
                              }}
                            >
                              <Trash2 className="h-4 w-4 text-destructive" />
                            </Button>
                          </>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </CardContent>
      </Card>

      {selectedDoc && (
        <Card>
          <CardHeader>
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div>
                <CardTitle>Document Inspector: {selectedDoc.title}</CardTitle>
                <CardDescription>
                  SHA-256: {selectedDoc.sha256_hash.slice(0, 16)}… · Storage: {selectedDoc.storage_backend} ·{" "}
                  {selectedDoc.assets.length} extracted visual assets
                </CardDescription>
              </div>
              {isAdmin && (
                <div className="flex items-center gap-2">
                  <Label className="text-xs">Status:</Label>
                  <Select
                    className="h-8 text-xs w-36"
                    value={selectedDoc.verification_status}
                    onChange={async (e) => {
                      await api.updateDocument(selectedDoc.id, {
                        verification_status: e.target.value,
                      });
                      await loadDocuments();
                      await handleInspectDocument(selectedDoc.id);
                    }}
                  >
                    <option value="approved">approved</option>
                    <option value="pending_review">pending_review</option>
                    <option value="rejected">rejected</option>
                    <option value="removed">removed</option>
                  </Select>
                </div>
              )}
            </div>
          </CardHeader>
          <CardContent className="space-y-4">
            {selectedDoc.assets.length > 0 && (
              <div className="rounded-md border border-border p-3 bg-muted/20">
                <p className="text-xs font-medium mb-2">
                  Preserved Diagrams & Visual Assets ({selectedDoc.assets.length})
                </p>
                <div className="flex flex-wrap gap-2">
                  {selectedDoc.assets.map((a) => (
                    <Badge key={a.id} variant="outline">
                      {a.asset_type} · {a.width}×{a.height}px
                      {a.slide_number ? ` · Slide ${a.slide_number}` : ""}
                      {a.page_number ? ` · Page ${a.page_number}` : ""}
                    </Badge>
                  ))}
                </div>
              </div>
            )}

            <div className="space-y-3">
              <p className="text-xs font-medium text-muted-foreground">
                Indexed Semantic Chunks ({chunks.length})
              </p>
              {chunks.length === 0 ? (
                <p className="text-sm text-muted-foreground">
                  No active chunks indexed yet (check Ingestion Status).
                </p>
              ) : (
                chunks.map((c) => (
                  <div key={c.id} className="rounded-md border border-border p-3 space-y-2">
                    <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
                      <div className="flex flex-wrap items-center gap-1.5">
                        <Badge variant="secondary">#{c.sequence_number}</Badge>
                        {c.slide_number && <Badge variant="outline">Slide {c.slide_number}</Badge>}
                        {c.page_number && <Badge variant="outline">Page {c.page_number}</Badge>}
                        <Badge variant="outline">{c.pedagogical_type}</Badge>
                        <span className="text-muted-foreground">{c.token_count} tok</span>
                      </div>
                      {canManage && (
                        <div className="flex items-center gap-2">
                          <Select
                            className="h-7 text-xs w-40"
                            value={c.topic_id || ""}
                            onChange={async (e) => {
                              if (!e.target.value) return;
                              await api.updateChunk(c.id, { topic_id: e.target.value });
                              await handleInspectDocument(selectedDoc.id);
                            }}
                          >
                            <option value="">Assign Topic...</option>
                            {allTopics.map((t) => (
                              <option key={t.id} value={t.id}>
                                {t.title}
                              </option>
                            ))}
                          </Select>
                        </div>
                      )}
                    </div>
                    <p className="text-xs whitespace-pre-wrap leading-relaxed text-foreground">
                      {c.chunk_text}
                    </p>
                  </div>
                ))
              )}
            </div>
          </CardContent>
        </Card>
      )}
    </div>
  );
}
