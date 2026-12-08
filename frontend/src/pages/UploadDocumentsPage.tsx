import React, { useEffect, useState } from "react";
import { CheckCircle2, FileUp, Upload } from "lucide-react";
import { Link, useSearchParams } from "react-router-dom";
import { api, ApiError } from "@/api/client";
import { Alert } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input, Label, Select } from "@/components/ui/input";
import type {
  Course,
  CourseDetail,
  DocumentContentType,
  DocumentUploadResponse,
} from "@/types/api";

const CONTENT_TYPES: Array<{ value: DocumentContentType; label: string }> = [
  { value: "professor_ppt", label: "Professor PPT / Slides" },
  { value: "syllabus", label: "Official Syllabus" },
  { value: "lecture_notes", label: "Lecture Notes" },
  { value: "pyq", label: "Previous-Year Questions (PYQ)" },
  { value: "solved_examples", label: "Solved Examples / Numericals" },
  { value: "reference_book", label: "Reference Book / Chapter" },
  { value: "supplementary", label: "Supplementary Material" },
];

export function UploadDocumentsPage() {
  const [searchParams] = useSearchParams();
  const [courses, setCourses] = useState<Course[]>([]);
  const [courseId, setCourseId] = useState(searchParams.get("courseId") || "");
  const [courseDetail, setCourseDetail] = useState<CourseDetail | null>(null);

  const [file, setFile] = useState<File | null>(null);
  const [title, setTitle] = useState("");
  const [contentType, setContentType] = useState<DocumentContentType>("professor_ppt");
  const [unitId, setUnitId] = useState("");
  const [topicId, setTopicId] = useState("");
  const [author, setAuthor] = useState("");
  const [source, setSource] = useState("");
  const [licenseType, setLicenseType] = useState("");

  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [result, setResult] = useState<DocumentUploadResponse | null>(null);

  useEffect(() => {
    api
      .listCourses()
      .then((list) => {
        setCourses(list);
        if (!courseId && list[0]) setCourseId(list[0].id);
      })
      .catch((err) => setError(err instanceof ApiError ? err.message : "Failed to load courses"));
  }, []);

  useEffect(() => {
    if (!courseId) {
      setCourseDetail(null);
      return;
    }
    api
      .getCourseDetail(courseId)
      .then((d) => {
        setCourseDetail(d);
        setUnitId("");
        setTopicId("");
      })
      .catch(() => setCourseDetail(null));
  }, [courseId]);

  const availableTopics =
    courseDetail?.units.flatMap((u) => (!unitId || u.id === unitId ? u.topics : [])) || [];

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!file || !courseId) return;
    setError(null);
    setResult(null);
    setSubmitting(true);
    try {
      const res = await api.uploadCourseDocument(courseId, {
        file,
        title: title.trim() || undefined,
        content_type: contentType,
        unit_id: unitId || undefined,
        topic_id: topicId || undefined,
        attribution_author: author.trim() || undefined,
        attribution_source: source.trim() || undefined,
        license_type: licenseType.trim() || undefined,
      });
      setResult(res);
      setFile(null);
      setTitle("");
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Upload failed");
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-2xl font-semibold tracking-tight">Upload Academic Materials</h1>
        <p className="text-sm text-muted-foreground">
          Upload PDF, PPTX, DOCX, or TXT materials. Duplicate files are detected automatically by SHA-256 checksum.
        </p>
      </div>

      {error && <Alert variant="destructive">{error}</Alert>}

      {result && (
        <Card className="border-emerald-300 bg-emerald-50/40">
          <CardHeader className="pb-2">
            <div className="flex items-center justify-between">
              <CardTitle className="flex items-center gap-2 text-emerald-800">
                <CheckCircle2 className="h-4 w-4" />
                {result.duplicate ? "Duplicate Upload Detected" : "Upload Queued for Processing"}
              </CardTitle>
              <Badge variant={result.duplicate ? "warning" : "success"}>
                {result.job?.status || result.document.latest_job_status || "queued"}
              </Badge>
            </div>
            <CardDescription>{result.message}</CardDescription>
          </CardHeader>
          <CardContent className="flex flex-wrap gap-3 text-xs">
            <Link to="/ingestion" className="text-primary font-medium hover:underline">
              Monitor in Ingestion Status →
            </Link>
            <Link to="/documents" className="text-primary font-medium hover:underline">
              View in Document Library →
            </Link>
          </CardContent>
        </Card>
      )}

      <Card>
        <CardHeader>
          <CardTitle>Document Upload & Metadata</CardTitle>
          <CardDescription>
            Provide optional unit/topic hints; Stage 3 will also auto-classify headings and slides.
          </CardDescription>
        </CardHeader>
        <CardContent>
          <form onSubmit={handleSubmit} className="grid gap-4 md:grid-cols-2">
            <div className="space-y-1.5">
              <Label htmlFor="uploadCourse">Course</Label>
              <Select
                id="uploadCourse"
                required
                value={courseId}
                onChange={(e) => setCourseId(e.target.value)}
              >
                <option value="">Select course...</option>
                {courses.map((c) => (
                  <option key={c.id} value={c.id}>
                    {c.code} — {c.title}
                  </option>
                ))}
              </Select>
            </div>

            <div className="space-y-1.5">
              <Label htmlFor="uploadContentType">Content Type</Label>
              <Select
                id="uploadContentType"
                value={contentType}
                onChange={(e) => setContentType(e.target.value as DocumentContentType)}
              >
                {CONTENT_TYPES.map((ct) => (
                  <option key={ct.value} value={ct.value}>
                    {ct.label}
                  </option>
                ))}
              </Select>
            </div>

            <div className="space-y-1.5 md:col-span-2">
              <Label htmlFor="uploadFile">File (PDF, PPTX, DOCX, TXT)</Label>
              <div className="rounded-md border border-dashed border-border p-4 bg-muted/20 flex items-center justify-between gap-4">
                <div className="flex items-center gap-3 min-w-0">
                  <FileUp className="h-5 w-5 text-muted-foreground shrink-0" />
                  <input
                    id="uploadFile"
                    type="file"
                    accept=".pdf,.pptx,.docx,.txt"
                    required
                    className="text-sm file:mr-3 file:rounded-md file:border file:border-border file:bg-card file:px-3 file:py-1 file:text-xs file:font-medium"
                    onChange={(e) => {
                      const picked = e.target.files?.[0] || null;
                      setFile(picked);
                      if (picked && !title) {
                        setTitle(picked.name.replace(/\.[^.]+$/, ""));
                      }
                    }}
                  />
                </div>
                {file && (
                  <Badge variant="outline">
                    {(file.size / 1024).toFixed(1)} KB
                  </Badge>
                )}
              </div>
            </div>

            <div className="space-y-1.5 md:col-span-2">
              <Label htmlFor="uploadTitle">Document Title</Label>
              <Input
                id="uploadTitle"
                placeholder="e.g. Lecture 4 - DFA Minimization Slides"
                value={title}
                onChange={(e) => setTitle(e.target.value)}
              />
            </div>

            <div className="space-y-1.5">
              <Label>Unit Hint (Optional)</Label>
              <Select value={unitId} onChange={(e) => setUnitId(e.target.value)}>
                <option value="">Auto-detect across course</option>
                {courseDetail?.units.map((u) => (
                  <option key={u.id} value={u.id}>
                    Unit {u.unit_number ?? u.sequence_order}: {u.title}
                  </option>
                ))}
              </Select>
            </div>

            <div className="space-y-1.5">
              <Label>Topic Hint (Optional)</Label>
              <Select value={topicId} onChange={(e) => setTopicId(e.target.value)}>
                <option value="">Auto-detect topic</option>
                {availableTopics.map((t) => (
                  <option key={t.id} value={t.id}>
                    {t.title}
                  </option>
                ))}
              </Select>
            </div>

            <div className="space-y-1.5">
              <Label>Attribution Author (Optional)</Label>
              <Input
                placeholder="Prof. A. Sharma"
                value={author}
                onChange={(e) => setAuthor(e.target.value)}
              />
            </div>

            <div className="space-y-1.5">
              <Label>Source / License (Optional)</Label>
              <div className="grid grid-cols-2 gap-2">
                <Input
                  placeholder="Course LMS / Lecture"
                  value={source}
                  onChange={(e) => setSource(e.target.value)}
                />
                <Input
                  placeholder="University Fair Use"
                  value={licenseType}
                  onChange={(e) => setLicenseType(e.target.value)}
                />
              </div>
            </div>

            <div className="md:col-span-2 flex justify-end">
              <Button type="submit" disabled={submitting || !file || !courseId}>
                <Upload className="h-4 w-4" />
                {submitting ? "Uploading..." : "Upload & Queue Ingestion"}
              </Button>
            </div>
          </form>
        </CardContent>
      </Card>
    </div>
  );
}
