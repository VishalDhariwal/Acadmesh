import React, { useState } from "react";
import { CheckCircle2, PackageCheck, UploadCloud } from "lucide-react";
import { api, ApiError, localApi } from "@/api/client";
import { useAuth } from "@/app/auth-context";
import { useRuntime } from "@/app/runtime-context";
import { Alert } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input, Label } from "@/components/ui/input";
import type { ContributorExportResult } from "@/types/api";

export function DesktopContributorPage() {
  const { sidecarUrl, localProfile } = useRuntime();
  const { user, login, logout } = useAuth();

  const [files, setFiles] = useState<File[]>([]);
  const [courseCode, setCourseCode] = useState("CS201");
  const [courseTitle, setCourseTitle] = useState("Data Structures and Algorithms");
  const [branchCode, setBranchCode] = useState(localProfile?.branch_code || "CSE");
  const [semesterNumber, setSemesterNumber] = useState(
    String(localProfile?.current_semester_number || 3),
  );
  const [versionLabel, setVersionLabel] = useState("v1.0");
  const [vectorEncoding, setVectorEncoding] = useState<"float16" | "float32">("float16");
  const [selfCheckQuery, setSelfCheckQuery] = useState("stack and queue complexity");
  const [result, setResult] = useState<ContributorExportResult | null>(null);
  const [building, setBuilding] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [publishFile, setPublishFile] = useState<File | null>(null);
  const [publishMsg, setPublishMsg] = useState<string | null>(null);

  const handleBuild = async (e: React.FormEvent) => {
    e.preventDefault();
    if (files.length === 0) {
      setError("Select at least one course document (PDF, PPTX, DOCX, or TXT).");
      return;
    }
    setBuilding(true);
    setError(null);
    setResult(null);
    try {
      const res = await localApi.contributorExportPackage(sidecarUrl, {
        files,
        university_slug: localProfile?.university_slug || "example-university",
        university_name: localProfile?.university_name || "Example University",
        program_code: localProfile?.program_code || "BTECH",
        program_name: localProfile?.program_name || "B.Tech",
        branch_code: branchCode.trim(),
        branch_name: branchCode.trim(),
        academic_year_label: localProfile?.academic_year_label || "2026-27",
        semester_number: Number(semesterNumber) || 3,
        course_code: courseCode.trim().toUpperCase(),
        course_title: courseTitle.trim(),
        course_version_label: versionLabel.trim(),
        package_mode: "processed",
        vector_encoding: vectorEncoding,
        contributor_name: user?.full_name || "Contributor",
        self_check_query: selfCheckQuery.trim() || undefined,
      });
      setResult(res);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Package build failed.");
    } finally {
      setBuilding(false);
    }
  };

  const handlePublish = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!publishFile) return;
    setError(null);
    setPublishMsg(null);
    try {
      const res = await api.importCoursePackage(publishFile, {
        create_course_if_missing: true,
        publish_now: true,
        version_label: versionLabel.trim(),
      });
      setPublishMsg(
        `Published ${res.course_code} ${res.version_label} (${res.chunks_imported} chunks) to server.`,
      );
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Server publish failed.");
    }
  };

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-2xl font-semibold tracking-tight">Contributor Package Builder</h1>
        <p className="text-sm text-muted-foreground">
          Process university materials once on your computer, run a quality self-check, and export
          a compact <code>.studyos.zip</code> package.
        </p>
      </div>

      {error && <Alert variant="destructive">{error}</Alert>}
      {publishMsg && <Alert variant="default">{publishMsg}</Alert>}

      <Card>
        <CardHeader>
          <CardTitle className="text-lg">Build & Self-Check Course Package</CardTitle>
          <CardDescription>
            Uses the shared CPU extraction, semantic chunking, and BGE embedding pipeline.
          </CardDescription>
        </CardHeader>
        <CardContent>
          <form onSubmit={handleBuild} className="space-y-4">
            <div className="grid gap-3 sm:grid-cols-3">
              <div>
                <Label htmlFor="contrib-code">Course Code</Label>
                <Input
                  id="contrib-code"
                  value={courseCode}
                  onChange={(e) => setCourseCode(e.target.value)}
                />
              </div>
              <div>
                <Label htmlFor="contrib-title">Course Title</Label>
                <Input
                  id="contrib-title"
                  value={courseTitle}
                  onChange={(e) => setCourseTitle(e.target.value)}
                />
              </div>
              <div>
                <Label htmlFor="contrib-branch">Branch</Label>
                <Input
                  id="contrib-branch"
                  value={branchCode}
                  onChange={(e) => setBranchCode(e.target.value)}
                />
              </div>
              <div>
                <Label htmlFor="contrib-sem">Semester</Label>
                <Input
                  id="contrib-sem"
                  type="number"
                  value={semesterNumber}
                  onChange={(e) => setSemesterNumber(e.target.value)}
                />
              </div>
              <div>
                <Label htmlFor="contrib-ver">Version</Label>
                <Input
                  id="contrib-ver"
                  value={versionLabel}
                  onChange={(e) => setVersionLabel(e.target.value)}
                />
              </div>
              <div>
                <Label htmlFor="contrib-enc">Vector Encoding</Label>
                <select
                  id="contrib-enc"
                  className="mt-1 w-full rounded-md border border-border bg-background px-3 py-2 text-sm"
                  value={vectorEncoding}
                  onChange={(e) => setVectorEncoding(e.target.value as "float16" | "float32")}
                >
                  <option value="float16">float16 (Low-Egress Compact)</option>
                  <option value="float32">float32 (Full Precision)</option>
                </select>
              </div>
            </div>

            <div>
              <Label htmlFor="contrib-files">Course Documents (PDF, PPTX, DOCX, TXT)</Label>
              <Input
                id="contrib-files"
                type="file"
                multiple
                accept=".pdf,.pptx,.docx,.txt"
                onChange={(e) => setFiles(Array.from(e.target.files || []))}
              />
            </div>

            <div>
              <Label htmlFor="contrib-query">Self-Check Test Query</Label>
              <Input
                id="contrib-query"
                value={selfCheckQuery}
                onChange={(e) => setSelfCheckQuery(e.target.value)}
              />
            </div>

            <Button type="submit" disabled={building}>
              <PackageCheck className="h-4 w-4" />
              {building ? "Building & Checking..." : "Build & Self-Check Package"}
            </Button>
          </form>

          {result && (
            <div className="mt-4 rounded-md border border-border p-4 space-y-2 bg-muted/20">
              <div className="flex items-center justify-between">
                <span className="font-medium text-sm flex items-center gap-1.5">
                  <CheckCircle2 className="h-4 w-4 text-emerald-600" />
                  Built {result.course_code} {result.version_label}
                </span>
                <Badge variant={result.self_check.valid ? "success" : "secondary"}>
                  {result.self_check.chunks_count} chunks ·{" "}
                  {(result.archive_size_bytes / 1024).toFixed(1)} KB
                </Badge>
              </div>
              <p className="text-xs text-muted-foreground break-all">
                Saved at: <code>{result.output_path}</code>
              </p>
            </div>
          )}
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle className="text-lg">Optional University Server Publish</CardTitle>
          <CardDescription>
            Sign in only when publishing an approved package to a central StudyOS library server.
          </CardDescription>
        </CardHeader>
        <CardContent>
          {!user ? (
            <div className="flex flex-wrap gap-2 items-end">
              <div>
                <Label>Contributor Email</Label>
                <Input value={email} onChange={(e) => setEmail(e.target.value)} />
              </div>
              <div>
                <Label>Password</Label>
                <Input
                  type="password"
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                />
              </div>
              <Button
                type="button"
                variant="outline"
                onClick={() => void login(email, password)}
              >
                Sign In to Publish
              </Button>
            </div>
          ) : (
            <form onSubmit={handlePublish} className="space-y-3">
              <div className="flex items-center justify-between text-xs">
                <span>
                  Signed in as <strong>{user.full_name}</strong> ({user.email})
                </span>
                <Button type="button" variant="ghost" size="sm" onClick={() => void logout()}>
                  Sign out
                </Button>
              </div>
              <div className="flex flex-wrap gap-2 items-center">
                <Input
                  type="file"
                  accept=".zip,.studyos.zip"
                  onChange={(e) => setPublishFile(e.target.files?.[0] || null)}
                />
                <Button type="submit" disabled={!publishFile}>
                  <UploadCloud className="h-4 w-4" />
                  Publish to Server
                </Button>
              </div>
            </form>
          )}
        </CardContent>
      </Card>
    </div>
  );
}
