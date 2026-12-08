import React, { useEffect, useState } from "react";
import { Check, Flag, GitCommit, Plus, Trash2, X } from "lucide-react";
import { api, ApiError } from "@/api/client";
import { useAuth } from "@/app/auth-context";
import { Alert } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input, Label, Select } from "@/components/ui/input";
import type {
  Course,
  CourseContributor,
  CourseVersion,
  DocumentReport,
  VerificationQueueItem,
} from "@/types/api";

export function CourseContributorsPage() {
  const { hasAnyRole } = useAuth();
  const isAdmin = hasAnyRole("super_admin", "admin");

  const [courses, setCourses] = useState<Course[]>([]);
  const [courseId, setCourseId] = useState("");
  const [contributors, setContributors] = useState<CourseContributor[]>([]);
  const [versions, setVersions] = useState<CourseVersion[]>([]);
  const [queue, setQueue] = useState<VerificationQueueItem[]>([]);
  const [reports, setReports] = useState<DocumentReport[]>([]);
  const [error, setError] = useState<string | null>(null);

  const [contribEmail, setContribEmail] = useState("");
  const [permLevel, setPermLevel] = useState<"uploader" | "editor" | "maintainer">("uploader");
  const [verLabel, setVerLabel] = useState("v1.1");
  const [verChangelog, setVerChangelog] = useState("");

  useEffect(() => {
    api
      .listCourses()
      .then((list) => {
        setCourses(list);
        if (list[0]) setCourseId(list[0].id);
      })
      .catch((err) => setError(err instanceof ApiError ? err.message : "Failed to load courses"));
  }, []);

  const loadCourseLibraryData = async (cid = courseId) => {
    setError(null);
    try {
      const [qItems, adminReports] = await Promise.all([
        api.listVerificationQueue(cid || undefined),
        isAdmin ? api.listAdminReports() : Promise.resolve([]),
      ]);
      setQueue(qItems);
      setReports(adminReports);

      if (cid) {
        const [contribs, vers] = await Promise.all([
          api.listContributors(cid).catch(() => []),
          api.listCourseVersions(cid).catch(() => []),
        ]);
        setContributors(contribs);
        setVersions(vers);
      }
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to load library data");
    }
  };

  useEffect(() => {
    loadCourseLibraryData(courseId);
  }, [courseId]);

  const handleAddContributor = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!courseId) return;
    setError(null);
    try {
      await api.addContributor(courseId, { email: contribEmail, permission_level: permLevel });
      setContribEmail("");
      await loadCourseLibraryData();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to assign contributor");
    }
  };

  const handleCreateVersion = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!courseId) return;
    setError(null);
    try {
      await api.createCourseVersion(courseId, {
        label: verLabel,
        changelog: verChangelog || undefined,
        publish_now: true,
      });
      setVerChangelog("");
      await loadCourseLibraryData();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to publish course version");
    }
  };

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-2xl font-semibold tracking-tight">Shared Library & Contributors</h1>
        <p className="text-sm text-muted-foreground">
          Assign authorized course contributors, verify pending materials, publish course versions, and resolve reports.
        </p>
      </div>

      {error && <Alert variant="destructive">{error}</Alert>}

      <Card>
        <CardHeader>
          <CardTitle>Select Course</CardTitle>
        </CardHeader>
        <CardContent>
          <div className="max-w-md space-y-1.5">
            <Label>Active Course</Label>
            <Select value={courseId} onChange={(e) => setCourseId(e.target.value)}>
              <option value="">All Courses</option>
              {courses.map((c) => (
                <option key={c.id} value={c.id}>
                  {c.code} — {c.title}
                </option>
              ))}
            </Select>
          </div>
        </CardContent>
      </Card>

      {courseId && (
        <div className="grid gap-6 lg:grid-cols-2">
          <Card>
            <CardHeader>
              <CardTitle>Authorized Course Contributors ({contributors.length})</CardTitle>
              <CardDescription>
                Uploaders submit for review; Maintainers can also verify and publish versions
              </CardDescription>
            </CardHeader>
            <CardContent className="space-y-4">
              <form onSubmit={handleAddContributor} className="grid gap-2 sm:grid-cols-4">
                <Input
                  className="sm:col-span-2"
                  type="email"
                  required
                  placeholder="student@bennett.edu.in"
                  value={contribEmail}
                  onChange={(e) => setContribEmail(e.target.value)}
                />
                <Select
                  value={permLevel}
                  onChange={(e) =>
                    setPermLevel(e.target.value as "uploader" | "editor" | "maintainer")
                  }
                >
                  <option value="uploader">uploader</option>
                  <option value="editor">editor</option>
                  <option value="maintainer">maintainer</option>
                </Select>
                <Button type="submit" size="sm">
                  <Plus className="h-3.5 w-3.5" /> Assign
                </Button>
              </form>

              <div className="divide-y divide-border text-sm">
                {contributors.map((c) => (
                  <div key={c.id} className="py-2.5 flex items-center justify-between">
                    <div>
                      <span className="font-medium">{c.full_name}</span>{" "}
                      <span className="text-xs text-muted-foreground">({c.email})</span>
                    </div>
                    <div className="flex items-center gap-2">
                      <Badge variant="secondary">{c.permission_level}</Badge>
                      <Button
                        variant="ghost"
                        size="icon"
                        onClick={async () => {
                          await api.removeContributor(courseId, c.user_id);
                          await loadCourseLibraryData();
                        }}
                      >
                        <Trash2 className="h-4 w-4 text-destructive" />
                      </Button>
                    </div>
                  </div>
                ))}
                {contributors.length === 0 && (
                  <p className="text-sm text-muted-foreground py-2">No contributors assigned yet.</p>
                )}
              </div>
            </CardContent>
          </Card>

          <Card>
            <CardHeader>
              <CardTitle className="flex items-center gap-2">
                <GitCommit className="h-4 w-4" /> Course Versions ({versions.length})
              </CardTitle>
              <CardDescription>Snapshot and publish processed shared library releases</CardDescription>
            </CardHeader>
            <CardContent className="space-y-4">
              <form onSubmit={handleCreateVersion} className="grid gap-2 sm:grid-cols-3">
                <Input
                  required
                  placeholder="v1.1"
                  value={verLabel}
                  onChange={(e) => setVerLabel(e.target.value)}
                />
                <Input
                  placeholder="Changelog note"
                  value={verChangelog}
                  onChange={(e) => setVerChangelog(e.target.value)}
                />
                <Button type="submit" size="sm">
                  Publish Snapshot
                </Button>
              </form>

              <div className="divide-y divide-border text-sm">
                {versions.map((v) => (
                  <div key={v.id} className="py-2.5 flex items-center justify-between">
                    <div>
                      <span className="font-medium">
                        {v.label} (#{v.version_number})
                      </span>
                      {v.changelog && (
                        <p className="text-xs text-muted-foreground">{v.changelog}</p>
                      )}
                    </div>
                    <Badge variant={v.status === "published" ? "success" : "outline"}>
                      {v.status}
                    </Badge>
                  </div>
                ))}
              </div>
            </CardContent>
          </Card>
        </div>
      )}

      <Card>
        <CardHeader>
          <CardTitle>Document Verification Queue ({queue.length})</CardTitle>
          <CardDescription>
            Contributor uploads remain hidden from students until approved by an admin or maintainer
          </CardDescription>
        </CardHeader>
        <CardContent>
          {queue.length === 0 ? (
            <p className="text-sm text-muted-foreground">No pending uploads awaiting verification.</p>
          ) : (
            <div className="divide-y divide-border text-sm">
              {queue.map((item) => (
                <div
                  key={item.document_id}
                  className="py-3 flex flex-wrap items-center justify-between gap-3"
                >
                  <div>
                    <div className="font-medium">
                      {item.title}{" "}
                      <Badge variant="outline">{item.content_type}</Badge>
                    </div>
                    <div className="text-xs text-muted-foreground">
                      {item.course_code} · Uploaded by {item.uploader_email || "contributor"} ·{" "}
                      Attribution: {item.attribution_author || "N/A"} · License:{" "}
                      {item.license_type || "Unspecified"}
                    </div>
                  </div>
                  <div className="flex items-center gap-2">
                    <Button
                      size="sm"
                      onClick={async () => {
                        await api.updateDocument(item.document_id, {
                          verification_status: "approved",
                        });
                        await loadCourseLibraryData();
                      }}
                    >
                      <Check className="h-3.5 w-3.5" /> Approve
                    </Button>
                    <Button
                      variant="outline"
                      size="sm"
                      onClick={async () => {
                        await api.updateDocument(item.document_id, {
                          verification_status: "rejected",
                        });
                        await loadCourseLibraryData();
                      }}
                    >
                      <X className="h-3.5 w-3.5" /> Reject
                    </Button>
                  </div>
                </div>
              ))}
            </div>
          )}
        </CardContent>
      </Card>

      {isAdmin && (
        <Card>
          <CardHeader>
            <CardTitle className="flex items-center gap-2">
              <Flag className="h-4 w-4 text-amber-600" /> Reported Materials ({reports.length})
            </CardTitle>
            <CardDescription>Review flagged documents and remove unauthorized content</CardDescription>
          </CardHeader>
          <CardContent>
            {reports.length === 0 ? (
              <p className="text-sm text-muted-foreground">No document reports submitted.</p>
            ) : (
              <div className="divide-y divide-border text-sm">
                {reports.map((r) => (
                  <div key={r.id} className="py-3 flex flex-wrap items-center justify-between gap-3">
                    <div>
                      <div className="font-medium">
                        {r.document_title} <Badge variant="secondary">{r.course_code}</Badge>{" "}
                        <Badge variant={r.status === "open" ? "warning" : "outline"}>
                          {r.status}
                        </Badge>
                      </div>
                      <div className="text-xs text-muted-foreground">
                        Reason: {r.reason} {r.details ? `— ${r.details}` : ""} (by{" "}
                        {r.reporter_email || "user"})
                      </div>
                    </div>
                    {r.status === "open" && (
                      <div className="flex items-center gap-2">
                        <Button
                          variant="destructive"
                          size="sm"
                          onClick={async () => {
                            await api.resolveAdminReport(r.id, { action: "remove_document" });
                            await loadCourseLibraryData();
                          }}
                        >
                          Remove Material
                        </Button>
                        <Button
                          variant="outline"
                          size="sm"
                          onClick={async () => {
                            await api.resolveAdminReport(r.id, { action: "dismiss" });
                            await loadCourseLibraryData();
                          }}
                        >
                          Dismiss
                        </Button>
                      </div>
                    )}
                  </div>
                ))}
              </div>
            )}
          </CardContent>
        </Card>
      )}
    </div>
  );
}
