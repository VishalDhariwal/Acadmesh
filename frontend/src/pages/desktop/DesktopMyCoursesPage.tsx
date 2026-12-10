import React, { useEffect, useState } from "react";
import { FileText, Plus, StickyNote, Trash2, Upload } from "lucide-react";
import { ApiError, localApi } from "@/api/client";
import { useRuntime } from "@/app/runtime-context";
import { Alert } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input, Label } from "@/components/ui/input";
import type {
  InstalledSharedPackage,
  LocalCourse,
  LocalDocumentItem,
  LocalNoteItem,
} from "@/types/api";

export function DesktopMyCoursesPage() {
  const { sidecarUrl, refreshDesktopState } = useRuntime();
  const [packages, setPackages] = useState<InstalledSharedPackage[]>([]);
  const [localCourses, setLocalCourses] = useState<LocalCourse[]>([]);
  const [docs, setDocs] = useState<LocalDocumentItem[]>([]);
  const [notes, setNotes] = useState<LocalNoteItem[]>([]);
  const [selectedCourseCode, setSelectedCourseCode] = useState("");
  const [selectedCourseId, setSelectedCourseId] = useState("");
  const [noteTitle, setNoteTitle] = useState("");
  const [noteContent, setNoteContent] = useState("");
  const [uploadTitle, setUploadTitle] = useState("");
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const loadAll = async () => {
    try {
      const [pkgs, lcs, dList, nList] = await Promise.all([
        localApi.listInstalledPackages(sidecarUrl),
        localApi.listCourses(sidecarUrl),
        localApi.listDocuments(sidecarUrl),
        localApi.listNotes(sidecarUrl),
      ]);
      setPackages(pkgs);
      setLocalCourses(lcs);
      setDocs(dList);
      setNotes(nList);
      if (!selectedCourseCode && (pkgs[0] || lcs[0])) {
        const firstPkg = pkgs[0];
        const firstLocal = lcs[0];
        setSelectedCourseCode(firstPkg ? firstPkg.course_code : firstLocal.code);
        setSelectedCourseId(firstPkg ? firstPkg.course_id : firstLocal.id);
      }
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to load local courses.");
    }
  };

  useEffect(() => {
    void loadAll();
  }, [sidecarUrl]);

  const handleToggleMcp = async (pkg: InstalledSharedPackage) => {
    setError(null);
    try {
      if (pkg.selected_for_mcp) {
        await localApi.removeFromMcp(sidecarUrl, pkg.course_id, false);
      } else {
        await localApi.addToMcp(sidecarUrl, pkg.course_id);
      }
      await Promise.all([loadAll(), refreshDesktopState()]);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to update MCP selection.");
    }
  };

  const handleRemovePackage = async (pkg: InstalledSharedPackage) => {
    setError(null);
    setMessage(null);
    try {
      await localApi.removeFromMcp(sidecarUrl, pkg.course_id, true);
      setMessage(`Removed ${pkg.course_code} package (personal notes remain untouched).`);
      await Promise.all([loadAll(), refreshDesktopState()]);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to remove package.");
    }
  };

  const handleRollback = async (pkg: InstalledSharedPackage) => {
    setError(null);
    setMessage(null);
    try {
      const restored = await localApi.rollbackPackage(sidecarUrl, pkg.course_id);
      setMessage(`Rolled back ${restored.course_code} to ${restored.version_label}.`);
      await Promise.all([loadAll(), refreshDesktopState()]);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Rollback failed.");
    }
  };

  const handleUploadPersonal = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (!file || !selectedCourseCode) return;
    setBusy(true);
    setError(null);
    setMessage(null);
    try {
      const uploaded = await localApi.uploadDocument(sidecarUrl, {
        file,
        course_id: selectedCourseId || undefined,
        course_code: selectedCourseCode,
        content_type: "lecture_notes",
        title: uploadTitle.trim() || undefined,
      });
      setUploadTitle("");
      setMessage(
        `Indexed private file '${uploaded.title}' (${uploaded.chunk_count} chunks) for ${uploaded.course_code}.`,
      );
      await loadAll();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Personal document ingestion failed.");
    } finally {
      setBusy(false);
      e.target.value = "";
    }
  };

  const handleSaveNote = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!selectedCourseCode || !noteTitle.trim() || !noteContent.trim()) return;
    setBusy(true);
    setError(null);
    try {
      await localApi.createNote(sidecarUrl, {
        course_id: selectedCourseId || undefined,
        course_code: selectedCourseCode,
        title: noteTitle.trim(),
        content_md: noteContent.trim(),
      });
      setNoteTitle("");
      setNoteContent("");
      setMessage("Saved private Markdown note locally.");
      await loadAll();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to save note.");
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-2xl font-semibold tracking-tight">My Selected MCP Courses & Notes</h1>
        <p className="text-sm text-muted-foreground">
          Manage downloaded university packages and strictly private personal PDFs or notes.
        </p>
      </div>

      {message && <Alert variant="default">{message}</Alert>}
      {error && <Alert variant="destructive">{error}</Alert>}

      <div className="grid gap-4 md:grid-cols-2">
        {packages.map((pkg) => (
          <Card key={pkg.course_id}>
            <CardHeader className="pb-2">
              <div className="flex items-start justify-between gap-2">
                <div>
                  <CardTitle className="text-base">
                    {pkg.course_code} — {pkg.course_title}
                  </CardTitle>
                  <CardDescription>
                    {pkg.version_label} · {pkg.documents_count} docs · {pkg.chunks_count} chunks
                  </CardDescription>
                </div>
                <Badge variant={pkg.selected_for_mcp ? "success" : "secondary"}>
                  {pkg.selected_for_mcp ? "In MCP" : "Downloaded Only"}
                </Badge>
              </div>
            </CardHeader>
            <CardContent className="flex flex-wrap gap-2 justify-end">
              {pkg.has_rollback_backup && pkg.backup_version_label && (
                <Button size="sm" variant="outline" onClick={() => void handleRollback(pkg)}>
                  Rollback to {pkg.backup_version_label}
                </Button>
              )}
              <Button size="sm" variant="outline" onClick={() => void handleToggleMcp(pkg)}>
                {pkg.selected_for_mcp ? "Exclude from MCP" : "Include in MCP"}
              </Button>
              <Button size="sm" variant="ghost" onClick={() => void handleRemovePackage(pkg)}>
                <Trash2 className="h-3.5 w-3.5" />
                Remove Package
              </Button>
            </CardContent>
          </Card>
        ))}
      </div>

      <Card>
        <CardHeader>
          <CardTitle className="text-lg">Private Personal Knowledge (Never Shared)</CardTitle>
          <CardDescription>
            Attach personal handwritten PDFs, slides, or Markdown notes to any course locally.
          </CardDescription>
        </CardHeader>
        <CardContent className="space-y-4">
          <div className="grid gap-3 sm:grid-cols-2">
            <div>
              <Label htmlFor="personal-course">Course Code</Label>
              <Input
                id="personal-course"
                placeholder="e.g. CS201"
                value={selectedCourseCode}
                onChange={(e) => {
                  const val = e.target.value.toUpperCase();
                  setSelectedCourseCode(val);
                  const matchedPkg = packages.find((p) => p.course_code.toUpperCase() === val);
                  const matchedLocal = localCourses.find((c) => c.code.toUpperCase() === val);
                  setSelectedCourseId(matchedPkg?.course_id || matchedLocal?.id || "");
                }}
              />
            </div>
            <div>
              <Label htmlFor="personal-doc-title">Document Title (Optional)</Label>
              <Input
                id="personal-doc-title"
                placeholder="e.g. Handwritten Stack Notes"
                value={uploadTitle}
                onChange={(e) => setUploadTitle(e.target.value)}
              />
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-3">
            <label className="inline-flex items-center gap-2 rounded-md bg-primary text-primary-foreground px-3 py-2 text-xs font-medium cursor-pointer">
              <Upload className="h-3.5 w-3.5" />
              {busy ? "Processing..." : "Upload Personal PDF / PPTX / DOCX / TXT"}
              <input
                type="file"
                accept=".pdf,.pptx,.docx,.txt,.md"
                className="hidden"
                disabled={busy || !selectedCourseCode}
                onChange={handleUploadPersonal}
              />
            </label>
          </div>

          <form onSubmit={handleSaveNote} className="space-y-2 border-t border-border pt-4">
            <Label>Quick Personal Study Note</Label>
            <Input
              placeholder="Note title"
              value={noteTitle}
              onChange={(e) => setNoteTitle(e.target.value)}
            />
            <textarea
              className="w-full min-h-[84px] rounded-md border border-border bg-background px-3 py-2 text-sm"
              placeholder="Write your private formulas, mnemonics, or class summary..."
              value={noteContent}
              onChange={(e) => setNoteContent(e.target.value)}
            />
            <Button type="submit" size="sm" disabled={busy || !selectedCourseCode}>
              <Plus className="h-3.5 w-3.5" />
              Save Private Note
            </Button>
          </form>

          <div className="grid gap-3 md:grid-cols-2 pt-2">
            {docs.map((d) => (
              <div
                key={d.id}
                className="rounded-md border border-border p-3 flex items-center justify-between text-xs"
              >
                <div className="flex items-center gap-2">
                  <FileText className="h-4 w-4 text-muted-foreground" />
                  <div>
                    <p className="font-medium">{d.title}</p>
                    <p className="text-muted-foreground">
                      {d.course_code} · {d.chunk_count} chunks · Private
                    </p>
                  </div>
                </div>
              </div>
            ))}
            {notes.map((n) => (
              <div
                key={n.id}
                className="rounded-md border border-border p-3 flex items-center justify-between text-xs"
              >
                <div className="flex items-center gap-2">
                  <StickyNote className="h-4 w-4 text-muted-foreground" />
                  <div>
                    <p className="font-medium">{n.title}</p>
                    <p className="text-muted-foreground">
                      {n.course_code} · {n.chunk_count} chunks · Private Note
                    </p>
                  </div>
                </div>
              </div>
            ))}
          </div>
        </CardContent>
      </Card>
    </div>
  );
}
