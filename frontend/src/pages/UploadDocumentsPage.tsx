import React, { useEffect, useState } from "react";
import { CheckCircle2, FileUp, Package, PlusCircle, ShieldCheck, Upload } from "lucide-react";
import { Link, useSearchParams } from "react-router-dom";
import { api, ApiError } from "@/api/client";
import { Alert } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input, Label, Select } from "@/components/ui/input";
import type {
  AcademicProgram,
  AcademicYear,
  Course,
  CourseDetail,
  DocumentContentType,
  DocumentUploadResponse,
  PackageImportResult,
  PackageValidationResult,
  Semester,
  University,
} from "@/types/api";

const CONTENT_TYPES: Array<{ value: DocumentContentType; label: string }> = [
  { value: "syllabus", label: "Official Syllabus" },
  { value: "professor_ppt", label: "Professor PPT / Slides" },
  { value: "lecture_notes", label: "Lecture Notes" },
  { value: "pyq", label: "Previous-Year Questions (PYQ)" },
  { value: "solved_examples", label: "Solved Examples / Numericals" },
  { value: "reference_book", label: "Reference Material / Textbook" },
  { value: "assignment", label: "Assignment / Tutorial Sheet" },
  { value: "supplementary", label: "Supplementary Material" },
  { value: "other", label: "Other Academic Material" },
];

export function UploadDocumentsPage() {
  const [searchParams] = useSearchParams();
  const initialCourseId = searchParams.get("courseId") || "";

  const [university, setUniversity] = useState<University | null>(null);
  const [programs, setPrograms] = useState<AcademicProgram[]>([]);
  const [academicYears, setAcademicYears] = useState<AcademicYear[]>([]);
  const [semesters, setSemesters] = useState<Semester[]>([]);
  const [courses, setCourses] = useState<Course[]>([]);

  const [programId, setProgramId] = useState("");
  const [admissionBatch, setAdmissionBatch] = useState("");
  const [academicYearId, setAcademicYearId] = useState("");
  const [semesterId, setSemesterId] = useState("");
  const [academicSession, setAcademicSession] = useState("");
  const [courseId, setCourseId] = useState(initialCourseId);
  const [courseDetail, setCourseDetail] = useState<CourseDetail | null>(null);

  const [showRequestCourse, setShowRequestCourse] = useState(false);
  const [reqCode, setReqCode] = useState("");
  const [reqTitle, setReqTitle] = useState("");
  const [requestingCourse, setRequestingCourse] = useState(false);

  const [file, setFile] = useState<File | null>(null);
  const [title, setTitle] = useState("");
  const [contentType, setContentType] = useState<DocumentContentType>("professor_ppt");
  const [unitId, setUnitId] = useState("");
  const [topicId, setTopicId] = useState("");
  const [instructorName, setInstructorName] = useState("");
  const [courseSection, setCourseSection] = useState("");
  const [author, setAuthor] = useState("");
  const [source, setSource] = useState("");
  const [licenseType, setLicenseType] = useState("");
  const [classificationConfirmed, setClassificationConfirmed] = useState(false);

  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [result, setResult] = useState<DocumentUploadResponse | null>(null);

  const [pkgFile, setPkgFile] = useState<File | null>(null);
  const [pkgCreateIfMissing, setPkgCreateIfMissing] = useState(false);
  const [pkgPublishNow, setPkgPublishNow] = useState(true);
  const [pkgVersionLabel, setPkgVersionLabel] = useState("v1.0");
  const [pkgValidating, setPkgValidating] = useState(false);
  const [pkgImporting, setPkgImporting] = useState(false);
  const [pkgValidation, setPkgValidation] = useState<PackageValidationResult | null>(null);
  const [pkgImportResult, setPkgImportResult] = useState<PackageImportResult | null>(null);

  const loadHierarchy = async (targetCourseId = initialCourseId) => {
    try {
      const [u, progs, yrs, sems, courseList] = await Promise.all([
        api.getUniversity().catch(() => null),
        api.listPrograms().catch(() => []),
        api.listAcademicYears().catch(() => []),
        api.listSemesters().catch(() => []),
        api.listCourses({ scope: "all_semesters" }),
      ]);
      setUniversity(u);
      setPrograms(progs);
      setAcademicYears(yrs);
      setSemesters(sems);
      setCourses(courseList);

      const preselected =
        courseList.find((c) => c.id === targetCourseId) || courseList[0] || null;
      if (preselected) {
        setCourseId(preselected.id);
        if (preselected.program_id) setProgramId(preselected.program_id);
        if (preselected.academic_year_id) setAcademicYearId(preselected.academic_year_id);
        if (preselected.semester_id) setSemesterId(preselected.semester_id);
        if (preselected.academic_session) setAcademicSession(preselected.academic_session);
      } else {
        if (progs[0]) setProgramId(progs[0].id);
        const curYr = yrs.find((y) => y.is_current) || yrs[0];
        if (curYr) setAcademicYearId(curYr.id);
      }
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to load academic catalog");
    }
  };

  useEffect(() => {
    loadHierarchy();
  }, []);

  useEffect(() => {
    if (!courseId) {
      setCourseDetail(null);
      return;
    }
    const matched = courses.find((c) => c.id === courseId);
    if (matched) {
      if (matched.program_id) setProgramId(matched.program_id);
      if (matched.academic_year_id) setAcademicYearId(matched.academic_year_id);
      if (matched.semester_id) setSemesterId(matched.semester_id);
      if (matched.academic_session && !academicSession) {
        setAcademicSession(matched.academic_session);
      }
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

  const filteredSemesters = semesters.filter(
    (s) =>
      (!programId || s.program_id === programId) &&
      (!academicYearId || s.academic_year_id === academicYearId),
  );

  const filteredCourses = courses.filter(
    (c) =>
      (!programId || !c.program_id || c.program_id === programId) &&
      (!semesterId || !c.semester_id || c.semester_id === semesterId),
  );

  const availableTopics =
    courseDetail?.units.flatMap((u) => (!unitId || u.id === unitId ? u.topics : [])) || [];

  const handleRequestCourse = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!programId || !semesterId) {
      setError("Select Program and Semester before creating or requesting a course.");
      return;
    }
    setError(null);
    setNotice(null);
    setRequestingCourse(true);
    try {
      const created = await api.requestCourse({
        code: reqCode,
        title: reqTitle,
        program_id: programId,
        semester_id: semesterId,
        academic_session: academicSession.trim() || undefined,
        section: courseSection.trim() || undefined,
      });
      await loadHierarchy(created.id);
      setShowRequestCourse(false);
      setReqCode("");
      setReqTitle("");
      setNotice(
        created.approval_status === "pending_review"
          ? `Course request submitted for ${created.code} — ${created.title} (awaiting admin approval).`
          : `Created course ${created.code} — ${created.title} and selected it below.`,
      );
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to create or request course");
    } finally {
      setRequestingCourse(false);
    }
  };

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!file || !courseId || !classificationConfirmed) return;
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
        instructor_name: instructorName.trim() || undefined,
        course_section: courseSection.trim() || undefined,
        attribution_author: author.trim() || undefined,
        attribution_source: source.trim() || undefined,
        license_type: licenseType.trim() || undefined,
        expected_university_id: university?.id,
        expected_program_id: courseDetail?.program_id ? programId || undefined : undefined,
        expected_semester_id: courseDetail?.semester_id ? semesterId || undefined : undefined,
        require_classified_course: Boolean(programId && semesterId),
        classification_confirmed: classificationConfirmed,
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

  const handleValidatePackage = async () => {
    if (!pkgFile) return;
    setError(null);
    setPkgImportResult(null);
    setPkgValidating(true);
    try {
      const res = await api.validateCoursePackage(pkgFile, {
        target_course_id: pkgCreateIfMissing ? undefined : courseId || undefined,
        create_course_if_missing: pkgCreateIfMissing,
      });
      setPkgValidation(res);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Package validation failed");
    } finally {
      setPkgValidating(false);
    }
  };

  const handleImportPackage = async () => {
    if (!pkgFile) return;
    setError(null);
    setPkgImporting(true);
    try {
      const res = await api.importCoursePackage(pkgFile, {
        target_course_id: pkgCreateIfMissing ? undefined : courseId || undefined,
        create_course_if_missing: pkgCreateIfMissing,
        publish_now: pkgPublishNow,
        version_label: pkgVersionLabel.trim() || undefined,
      });
      setPkgImportResult(res);
      setNotice(
        `Imported package for ${res.course_code} (${res.chunks_imported} chunks, ${res.embeddings_recomputed} recomputed).`,
      );
      await loadHierarchy(res.course_id);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Package import failed");
    } finally {
      setPkgImporting(false);
    }
  };

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-2xl font-semibold tracking-tight">Upload Academic Materials</h1>
        <p className="text-sm text-muted-foreground">
          Classify university, program, semester, session, and course before uploading PDF, PPTX,
          DOCX, or TXT materials.
        </p>
      </div>

      {error && <Alert variant="destructive">{error}</Alert>}
      {notice && <Alert>{notice}</Alert>}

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
            <CardDescription>
              {result.message}
              {result.document.course_code
                ? ` · Inherited: ${[
                    result.document.course_code,
                    result.document.program_name,
                    result.document.semester_label,
                    result.document.academic_session,
                  ]
                    .filter(Boolean)
                    .join(" · ")}`
                : ""}
            </CardDescription>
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
          <CardTitle>Step 1: Academic Classification &amp; Course Selection</CardTitle>
          <CardDescription>
            Documents inherit their university, program, academic year, and semester cleanly from the
            parent course.
          </CardDescription>
        </CardHeader>
        <CardContent className="space-y-4">
          <div className="grid gap-4 md:grid-cols-3">
            <div className="space-y-1.5">
              <Label htmlFor="uploadUniversity">University</Label>
              <Input
                id="uploadUniversity"
                disabled
                value={university?.name || "Active University"}
              />
            </div>

            <div className="space-y-1.5">
              <Label htmlFor="uploadProgram">Academic Program</Label>
              <Select
                id="uploadProgram"
                value={programId}
                onChange={(e) => {
                  setProgramId(e.target.value);
                  setSemesterId("");
                }}
              >
                <option value="">All / Select program...</option>
                {programs.map((p) => (
                  <option key={p.id} value={p.id}>
                    {p.code} — {p.name}
                  </option>
                ))}
              </Select>
            </div>

            <div className="space-y-1.5">
              <Label htmlFor="uploadBatch">Admission Batch / Cohort (Optional)</Label>
              <Input
                id="uploadBatch"
                placeholder="e.g. 2024"
                value={admissionBatch}
                onChange={(e) => setAdmissionBatch(e.target.value)}
              />
            </div>

            <div className="space-y-1.5">
              <Label htmlFor="uploadAcademicYear">Academic Year</Label>
              <Select
                id="uploadAcademicYear"
                value={academicYearId}
                onChange={(e) => {
                  setAcademicYearId(e.target.value);
                  setSemesterId("");
                }}
              >
                <option value="">All Academic Years</option>
                {academicYears.map((y) => (
                  <option key={y.id} value={y.id}>
                    {y.label} {y.is_current ? "(Current)" : ""}
                  </option>
                ))}
              </Select>
            </div>

            <div className="space-y-1.5">
              <Label htmlFor="uploadSemester">Semester</Label>
              <Select
                id="uploadSemester"
                value={semesterId}
                onChange={(e) => setSemesterId(e.target.value)}
              >
                <option value="">All / Select semester...</option>
                {filteredSemesters.map((s) => (
                  <option key={s.id} value={s.id}>
                    {s.label}
                  </option>
                ))}
              </Select>
            </div>

            <div className="space-y-1.5">
              <Label htmlFor="uploadSession">Academic Session</Label>
              <Input
                id="uploadSession"
                placeholder="e.g. Monsoon 2026"
                value={academicSession}
                onChange={(e) => setAcademicSession(e.target.value)}
              />
            </div>
          </div>

          <div className="flex flex-wrap items-center justify-between gap-2 pt-1">
            <p className="text-xs text-muted-foreground">
              Select an existing course below, or request a missing course without creating duplicates.
            </p>
            <Button
              type="button"
              variant="outline"
              size="sm"
              onClick={() => setShowRequestCourse((v) => !v)}
            >
              <PlusCircle className="h-3.5 w-3.5" />
              {showRequestCourse ? "Cancel Course Request" : "Course Not Listed? Request / Create"}
            </Button>
          </div>

          {showRequestCourse && (
            <form
              onSubmit={handleRequestCourse}
              className="rounded-md border border-border bg-muted/30 p-3 grid gap-3 md:grid-cols-3"
            >
              <div className="space-y-1">
                <Label className="text-xs">New Course Code</Label>
                <Input
                  required
                  placeholder="CS305"
                  value={reqCode}
                  onChange={(e) => setReqCode(e.target.value)}
                />
              </div>
              <div className="space-y-1">
                <Label className="text-xs">New Course Title</Label>
                <Input
                  required
                  placeholder="Computer Networks"
                  value={reqTitle}
                  onChange={(e) => setReqTitle(e.target.value)}
                />
              </div>
              <div className="flex items-end">
                <Button type="submit" size="sm" disabled={requestingCourse}>
                  {requestingCourse ? "Submitting..." : "Create / Request Course"}
                </Button>
              </div>
            </form>
          )}
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle>Step 2: Document Details &amp; File Upload</CardTitle>
          <CardDescription>
            Confirm the course association, document category, and instructor details before queuing
            ingestion.
          </CardDescription>
        </CardHeader>
        <CardContent>
          <form onSubmit={handleSubmit} className="grid gap-4 md:grid-cols-2">
            <div className="space-y-1.5">
              <Label htmlFor="uploadCourse">Course / Subject</Label>
              <Select
                id="uploadCourse"
                required
                value={courseId}
                onChange={(e) => setCourseId(e.target.value)}
              >
                <option value="">Select course...</option>
                {filteredCourses.map((c) => (
                  <option key={c.id} value={c.id}>
                    {c.code} — {c.title}
                    {c.semester_label ? ` (${c.semester_label})` : ""}
                  </option>
                ))}
              </Select>
            </div>

            <div className="space-y-1.5">
              <Label htmlFor="uploadContentType">Document Type</Label>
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
                  <Badge variant="outline">{(file.size / 1024).toFixed(1)} KB</Badge>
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
              <Label htmlFor="uploadInstructor">Professor / Course Instructor (Optional)</Label>
              <Input
                id="uploadInstructor"
                placeholder="Dr. A. Sharma"
                value={instructorName}
                onChange={(e) => setInstructorName(e.target.value)}
              />
            </div>

            <div className="space-y-1.5">
              <Label htmlFor="uploadSection">Course Section (Optional)</Label>
              <Input
                id="uploadSection"
                placeholder="e.g. CSE-A / Lab Batch 2"
                value={courseSection}
                onChange={(e) => setCourseSection(e.target.value)}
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

            <div className="md:col-span-2 rounded-md border border-border bg-muted/30 p-3 flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-between">
              <label className="flex items-center gap-2 text-xs font-medium cursor-pointer">
                <input
                  type="checkbox"
                  checked={classificationConfirmed}
                  onChange={(e) => setClassificationConfirmed(e.target.checked)}
                />
                <span>
                  I confirm this material belongs to{" "}
                  <strong>{courseDetail?.code || "the selected course"}</strong>
                  {courseDetail?.program_name ? ` (${courseDetail.program_name})` : ""}
                  {courseDetail?.semester_label ? ` · ${courseDetail.semester_label}` : ""}.
                </span>
              </label>
              <Button
                type="submit"
                disabled={submitting || !file || !courseId || !classificationConfirmed}
              >
                <Upload className="h-4 w-4" />
                {submitting ? "Uploading..." : "Upload & Queue Ingestion"}
              </Button>
            </div>
          </form>
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle className="flex items-center gap-2">
            <Package className="h-4 w-4" />
            Alternative: Import Pre-Processed StudyOS Course Package (.zip)
          </CardTitle>
          <CardDescription>
            Contributors who processed materials locally via{" "}
            <code>python -m app.cli export-package</code> can validate and publish course chunks
            with precomputed embeddings without server recomputation.
          </CardDescription>
        </CardHeader>
        <CardContent className="space-y-4">
          <div className="grid gap-4 md:grid-cols-2">
            <div className="space-y-1.5">
              <Label htmlFor="pkgZipFile">Course Package Archive (.zip)</Label>
              <Input
                id="pkgZipFile"
                type="file"
                accept=".zip,application/zip"
                onChange={(e) => {
                  setPkgFile(e.target.files?.[0] || null);
                  setPkgValidation(null);
                  setPkgImportResult(null);
                }}
              />
            </div>

            <div className="space-y-1.5">
              <Label htmlFor="pkgVersionLabel">Course Version Label</Label>
              <Input
                id="pkgVersionLabel"
                value={pkgVersionLabel}
                onChange={(e) => setPkgVersionLabel(e.target.value)}
                placeholder="v1.0"
              />
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-4 text-xs">
            <label className="flex items-center gap-2 cursor-pointer">
              <input
                type="checkbox"
                checked={pkgCreateIfMissing}
                onChange={(e) => setPkgCreateIfMissing(e.target.checked)}
              />
              <span>Create course if missing (Admin only)</span>
            </label>
            <label className="flex items-center gap-2 cursor-pointer">
              <input
                type="checkbox"
                checked={pkgPublishNow}
                onChange={(e) => setPkgPublishNow(e.target.checked)}
              />
              <span>Publish course version immediately</span>
            </label>
          </div>

          <div className="flex flex-wrap gap-3">
            <Button
              type="button"
              variant="outline"
              disabled={!pkgFile || pkgValidating}
              onClick={handleValidatePackage}
            >
              <ShieldCheck className="h-4 w-4" />
              {pkgValidating ? "Validating..." : "Validate Package"}
            </Button>
            <Button
              type="button"
              disabled={!pkgFile || pkgImporting}
              onClick={handleImportPackage}
            >
              <Package className="h-4 w-4" />
              {pkgImporting ? "Importing..." : "Import Package (Zero Recompute)"}
            </Button>
          </div>

          {pkgValidation && (
            <div className="rounded-md border border-border bg-muted/20 p-3 space-y-2 text-xs">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <span className="font-semibold">
                  {pkgValidation.course_code} — {pkgValidation.course_title} (
                  {pkgValidation.package_mode})
                </span>
                <Badge variant={pkgValidation.valid ? "success" : "destructive"}>
                  {pkgValidation.valid ? "Compatible & Valid" : "Compatibility Issues"}
                </Badge>
              </div>
              {pkgValidation.embedding_provenance && (
                <p className="text-muted-foreground">
                  Embeddings: {pkgValidation.embedding_provenance.model_name} (
                  {pkgValidation.embedding_provenance.dimension}d ·{" "}
                  {pkgValidation.documents_count} docs · {pkgValidation.chunks_count} chunks)
                </p>
              )}
              {pkgValidation.issues.map((issue, idx) => (
                <p key={`${issue.code}-${idx}`} className="text-destructive">
                  [{issue.code}] {issue.message}
                </p>
              ))}
              {pkgValidation.warnings.map((warn, idx) => (
                <p key={`${warn.code}-${idx}`} className="text-amber-700">
                  [{warn.code}] {warn.message}
                </p>
              ))}
            </div>
          )}

          {pkgImportResult && (
            <div className="rounded-md border border-emerald-300 bg-emerald-50/40 p-3 text-xs space-y-1">
              <p className="font-semibold text-emerald-800">
                Imported {pkgImportResult.course_code} ({pkgImportResult.version_label} ·{" "}
                {pkgImportResult.published ? "Published" : "Draft"})
              </p>
              <p className="text-muted-foreground">
                {pkgImportResult.documents_imported} documents · {pkgImportResult.chunks_imported}{" "}
                chunks imported · {pkgImportResult.embeddings_recomputed} embeddings recomputed
              </p>
            </div>
          )}
        </CardContent>
      </Card>
    </div>
  );
}
