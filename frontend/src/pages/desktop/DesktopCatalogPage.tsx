import React, { useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";
import {
  CheckCircle2,
  CloudDownload,
  Download,
  FileArchive,
  HardDrive,
  PlugZap,
  Plus,
  RefreshCw,
  Search,
  Upload,
} from "lucide-react";
import { ApiError, localApi } from "@/api/client";
import { useRuntime } from "@/app/runtime-context";
import { Alert } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import type {
  LocalCatalogCourseStatus,
  PackageDownloadStatus,
  PackageUpdateInfo,
} from "@/types/api";

function formatBytes(bytes: number): string {
  if (bytes <= 0) return "0 KB";
  if (bytes < 1024 * 1024) return `${Math.max(1, Math.round(bytes / 1024))} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
}

export function DesktopCatalogPage({ onEditProfile }: { onEditProfile?: () => void }) {
  const navigate = useNavigate();
  const { sidecarUrl, catalogUrl, localProfile, refreshDesktopState } = useRuntime();
  const [courses, setCourses] = useState<LocalCatalogCourseStatus[]>([]);
  const [syncJobs, setSyncJobs] = useState<Record<string, PackageDownloadStatus>>({});
  const [updatesMap, setUpdatesMap] = useState<Record<string, PackageUpdateInfo>>({});
  const [checkedIds, setCheckedIds] = useState<string[]>([]);
  const [search, setSearch] = useState("");
  const [loading, setLoading] = useState(false);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [batchBusy, setBatchBusy] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const loadData = async () => {
    setLoading(true);
    setError(null);
    try {
      const [catList, jobs, updRes] = await Promise.all([
        localApi.getCatalog(sidecarUrl, {
          catalog_url: catalogUrl || undefined,
          use_profile_defaults: true,
          query: search.trim() || undefined,
        }),
        localApi.getSyncStatus(sidecarUrl).catch(() => []),
        localApi.checkUpdates(sidecarUrl, catalogUrl || undefined).catch(() => null),
      ]);
      setCourses(catList);
      const jobMap: Record<string, PackageDownloadStatus> = {};
      for (const j of jobs) jobMap[j.course_id] = j;
      setSyncJobs(jobMap);
      const uMap: Record<string, PackageUpdateInfo> = {};
      for (const u of updRes?.updates || []) uMap[u.course_id] = u;
      setUpdatesMap(uMap);
    } catch (err) {
      setError(
        err instanceof ApiError
          ? err.message
          : "No catalog loaded yet. Configure a catalog URL or import a .studyos.zip package.",
      );
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    void loadData();
  }, [sidecarUrl, catalogUrl, localProfile?.branch_code, localProfile?.current_semester_number]);

  const handleAddToMcp = async (courseId: string) => {
    setBusyId(courseId);
    setError(null);
    setMessage(null);
    try {
      const res = await localApi.addToMcp(sidecarUrl, courseId, catalogUrl || undefined);
      setMessage(
        `${res.course_code} (${res.course_title}) is downloaded and active in Local MCP.`,
      );
      await Promise.all([loadData(), refreshDesktopState()]);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to add course to MCP.");
    } finally {
      setBusyId(null);
    }
  };

  const handleDownloadAllSelected = async () => {
    const targets = checkedIds.length > 0 ? checkedIds : courses.map((c) => c.course_id);
    if (targets.length === 0) return;
    setBatchBusy(true);
    setError(null);
    setMessage(null);
    try {
      const res = await localApi.downloadAllSelected(
        sidecarUrl,
        targets,
        catalogUrl || undefined,
      );
      setMessage(
        `Synced ${res.succeeded_count}/${res.total_requested} selected courses into Local MCP.`,
      );
      setCheckedIds([]);
      await Promise.all([loadData(), refreshDesktopState()]);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Batch download failed.");
    } finally {
      setBatchBusy(false);
    }
  };

  const handleUpgradeOne = async (courseId: string) => {
    setBusyId(courseId);
    setError(null);
    setMessage(null);
    try {
      const res = await localApi.upgradePackage(sidecarUrl, courseId, catalogUrl || undefined);
      setMessage(
        `Upgraded ${res.course_code} to ${res.installed_package.version_label}. Personal notes remain untouched.`,
      );
      await Promise.all([loadData(), refreshDesktopState()]);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to upgrade course package.");
    } finally {
      setBusyId(null);
    }
  };

  const handleUpgradeAll = async () => {
    setBatchBusy(true);
    setError(null);
    setMessage(null);
    try {
      const res = await localApi.upgradeAllPackages(sidecarUrl, catalogUrl || undefined);
      setMessage(`Upgraded ${res.upgraded_count} outdated course packages safely.`);
      await Promise.all([loadData(), refreshDesktopState()]);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Batch upgrade failed.");
    } finally {
      setBatchBusy(false);
    }
  };

  const handleOfflineImport = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (!file) return;
    setError(null);
    setMessage(null);
    try {
      const installed = await localApi.importPackageFile(sidecarUrl, file, true);
      setMessage(
        `Imported offline package ${installed.course_code} (${installed.version_label}) cleanly.`,
      );
      await Promise.all([loadData(), refreshDesktopState()]);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to import .studyos.zip file.");
    } finally {
      e.target.value = "";
    }
  };

  const totalDownloadedBytes = courses
    .filter((c) => c.package_status === "downloaded" || c.package_status === "update_available")
    .reduce((acc, c) => acc + c.archive_size_bytes, 0);

  return (
    <div className="space-y-6">
      <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
        <div>
          <h1 className="text-2xl font-semibold tracking-tight">Semester Subjects & Catalog</h1>
          <p className="text-sm text-muted-foreground">
            {localProfile?.university_name || "StudyOS Library"} ·{" "}
            {localProfile?.branch_code || "All Branches"} · Semester{" "}
            {localProfile?.current_semester_number ?? "All"} (
            {localProfile?.academic_year_label || "2026-27"})
          </p>
        </div>
        <div className="flex flex-wrap gap-2">
          {onEditProfile && (
            <Button variant="outline" size="sm" onClick={onEditProfile}>
              Change Branch / Semester
            </Button>
          )}
          <label className="inline-flex items-center gap-1.5 rounded-md border border-border bg-card px-3 py-1.5 text-xs font-medium cursor-pointer hover:bg-accent">
            <FileArchive className="h-3.5 w-3.5" />
            Import .studyos.zip
            <input
              type="file"
              accept=".zip,.studyos.zip"
              className="hidden"
              onChange={handleOfflineImport}
            />
          </label>
          <Button
            size="sm"
            disabled={batchBusy || courses.length === 0}
            onClick={handleDownloadAllSelected}
          >
            <Download className="h-3.5 w-3.5" />
            {batchBusy
              ? "Downloading..."
              : checkedIds.length > 0
                ? `Download All Selected (${checkedIds.length})`
                : "Download All Selected"}
          </Button>
        </div>
      </div>

      <div className="grid gap-3 md:grid-cols-3">
        <Card className="border-primary/40 bg-primary/5">
          <CardHeader className="pb-2">
            <CardTitle className="text-sm flex items-center gap-2">
              <CloudDownload className="h-4 w-4 text-primary" />
              1. Download from Server
            </CardTitle>
            <CardDescription className="text-xs">
              Pick teacher-prepared courses below and click Add to MCP — no uploads needed.
            </CardDescription>
          </CardHeader>
        </Card>
        <Card>
          <CardHeader className="pb-2">
            <CardTitle className="text-sm flex items-center gap-2">
              <Upload className="h-4 w-4" />
              2. Upload Local Notes
            </CardTitle>
            <CardDescription className="text-xs">
              Optionally add your own PDFs, PPTX slides, or personal notes to local storage.
            </CardDescription>
          </CardHeader>
          <CardContent className="pt-0">
            <Button size="sm" variant="outline" onClick={() => navigate("/my-courses")}>
              Upload Local Files
            </Button>
          </CardContent>
        </Card>
        <Card>
          <CardHeader className="pb-2">
            <CardTitle className="text-sm flex items-center gap-2">
              <PlugZap className="h-4 w-4" />
              3. Connect ChatGPT / Claude
            </CardTitle>
            <CardDescription className="text-xs">
              Create & copy your MCP config so Claude or ChatGPT can answer from your syllabus.
            </CardDescription>
          </CardHeader>
          <CardContent className="pt-0">
            <Button size="sm" variant="outline" onClick={() => navigate("/mcp")}>
              Create & Connect MCP
            </Button>
          </CardContent>
        </Card>
      </div>

      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-2 flex-1 max-w-md">
          <Input
            placeholder="Search subjects by code or title..."
            value={search}
            onChange={(e) => setSearch(e.target.value)}
          />
          <Button variant="outline" size="sm" onClick={() => void loadData()} disabled={loading}>
            <Search className="h-3.5 w-3.5" />
            Search
          </Button>
        </div>
        <div className="flex items-center gap-2 text-xs text-muted-foreground">
          <HardDrive className="h-3.5 w-3.5" />
          <span>Local Package Footprint: {formatBytes(totalDownloadedBytes)}</span>
          <Button variant="ghost" size="sm" onClick={() => void loadData()}>
            <RefreshCw className="h-3.5 w-3.5" />
          </Button>
        </div>
      </div>

      {message && <Alert variant="default">{message}</Alert>}
      {error && <Alert variant="destructive">{error}</Alert>}

      {Object.keys(updatesMap).length > 0 && (
        <Alert variant="default">
          <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
            <span>
              <strong>{Object.keys(updatesMap).length} package update(s) available.</strong>{" "}
              Upgrades update university materials while keeping your personal notes untouched.
            </span>
            <Button size="sm" disabled={batchBusy} onClick={() => void handleUpgradeAll()}>
              <RefreshCw className="h-3.5 w-3.5" />
              Update All
            </Button>
          </div>
        </Alert>
      )}

      <div className="grid gap-4 md:grid-cols-2">
        {courses.map((course) => {
          const job = syncJobs[course.course_id];
          const isChecked = checkedIds.includes(course.course_id);
          const isDownloaded = course.package_status === "downloaded";
          return (
            <Card key={course.course_id}>
              <CardHeader className="pb-2">
                <div className="flex items-start justify-between gap-2">
                  <div className="flex items-start gap-2.5">
                    <input
                      type="checkbox"
                      aria-label={`Select ${course.course_code}`}
                      checked={isChecked}
                      onChange={(e) => {
                        setCheckedIds((prev) =>
                          e.target.checked
                            ? [...prev, course.course_id]
                            : prev.filter((id) => id !== course.course_id),
                        );
                      }}
                      className="mt-1 h-4 w-4"
                    />
                    <div>
                      <CardTitle className="text-base">
                        {course.course_code} — {course.course_title}
                      </CardTitle>
                      <CardDescription>
                        {course.branch_code || "Core"} · Sem {course.semester_number} ·{" "}
                        {course.latest_version_label} ({course.vector_encoding})
                      </CardDescription>
                    </div>
                  </div>
                  <Badge variant={isDownloaded ? "success" : "secondary"}>
                    {isDownloaded
                      ? "Downloaded"
                      : course.package_status === "update_available"
                        ? `Update Available: ${course.installed_version_label || "old"} -> ${course.latest_version_label}`
                        : "Available"}
                  </Badge>
                </div>
              </CardHeader>
              <CardContent className="space-y-3">
                {(updatesMap[course.course_id]?.changelog || course.changelog) &&
                  course.package_status === "update_available" && (
                    <div className="rounded bg-muted/50 px-2.5 py-1.5 text-xs text-muted-foreground">
                      <strong>Changelog:</strong>{" "}
                      {updatesMap[course.course_id]?.changelog || course.changelog}
                    </div>
                  )}
                <div className="flex flex-wrap gap-2 text-xs text-muted-foreground">
                  <span>{course.documents_count} docs</span>
                  <span>·</span>
                  <span>{course.chunks_count} chunks</span>
                  <span>·</span>
                  <span>{formatBytes(course.archive_size_bytes)}</span>
                  {course.selected_for_mcp && (
                    <>
                      <span>·</span>
                      <span className="text-emerald-600 font-medium">Active in MCP</span>
                    </>
                  )}
                </div>

                {job && job.status !== "downloaded" && (
                  <div className="space-y-1">
                    <div className="flex justify-between text-[11px] text-muted-foreground">
                      <span>{job.status}</span>
                      <span>{job.progress_pct.toFixed(0)}%</span>
                    </div>
                    <div className="h-1.5 w-full rounded bg-muted overflow-hidden">
                      <div
                        className="h-full bg-primary transition-all"
                        style={{ width: `${job.progress_pct}%` }}
                      />
                    </div>
                  </div>
                )}

                <div className="flex justify-end gap-2">
                  {course.package_status === "update_available" ? (
                    <Button
                      size="sm"
                      disabled={busyId === course.course_id}
                      onClick={() => void handleUpgradeOne(course.course_id)}
                    >
                      <RefreshCw className="h-3.5 w-3.5" />
                      {busyId === course.course_id
                        ? "Updating..."
                        : `Update to ${course.latest_version_label}`}
                    </Button>
                  ) : (
                    <Button
                      size="sm"
                      variant={course.selected_for_mcp && isDownloaded ? "outline" : "default"}
                      disabled={busyId === course.course_id}
                      onClick={() => void handleAddToMcp(course.course_id)}
                    >
                      {course.selected_for_mcp && isDownloaded ? (
                        <>
                          <CheckCircle2 className="h-3.5 w-3.5" />
                          Ready in MCP
                        </>
                      ) : (
                        <>
                          <Plus className="h-3.5 w-3.5" />
                          {busyId === course.course_id ? "Downloading..." : "Add to MCP"}
                        </>
                      )}
                    </Button>
                  )}
                </div>
              </CardContent>
            </Card>
          );
        })}
      </div>
    </div>
  );
}
