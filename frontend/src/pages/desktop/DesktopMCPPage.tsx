import React, { useEffect, useState } from "react";
import { Check, Copy, Search, ShieldAlert } from "lucide-react";
import { ApiError, localApi } from "@/api/client";
import { useRuntime } from "@/app/runtime-context";
import { Alert } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import type { KnowledgeSource, LocalQueryResponse, SelectedMCPCourse } from "@/types/api";

export function DesktopMCPPage() {
  const { sidecarUrl, mcpHttpUrl, localHealth, refreshDesktopState } = useRuntime();
  const [selectedCourses, setSelectedCourses] = useState<SelectedMCPCourse[]>([]);
  const [copiedKey, setCopiedKey] = useState<string | null>(null);
  const [query, setQuery] = useState("");
  const [source, setSource] = useState<KnowledgeSource>("both");
  const [inspectRes, setInspectRes] = useState<LocalQueryResponse | null>(null);
  const [searching, setSearching] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    void refreshDesktopState();
    localApi
      .listSelectedMcpCourses(sidecarUrl)
      .then(setSelectedCourses)
      .catch(() => setSelectedCourses([]));
  }, [sidecarUrl]);

  const stdioSnippet = JSON.stringify(
    {
      mcpServers: {
        "studyos-local": {
          command: "studyos-mcp",
          args: [],
        },
      },
    },
    null,
    2,
  );

  const httpSnippet = JSON.stringify(
    {
      mcpServers: {
        "studyos-local": {
          type: "streamable-http",
          url: mcpHttpUrl,
        },
      },
    },
    null,
    2,
  );

  const examPrepPrompt =
    "Help me prepare for my upcoming exam. Use StudyOS to read my course syllabus, explain the key topics from my teacher's lecture notes with citations, and quiz me using previous-year questions.";

  const handleCopy = async (key: string, text: string) => {
    try {
      await navigator.clipboard.writeText(text);
      setCopiedKey(key);
      setTimeout(() => setCopiedKey(null), 1500);
    } catch {
      // ignore clipboard errors in headless tests
    }
  };

  const handleInspect = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!query.trim()) return;
    setSearching(true);
    setError(null);
    try {
      const res = await localApi.queryLocal(sidecarUrl, {
        query: query.trim(),
        source,
        top_k: 6,
      });
      setInspectRes(res);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Local retrieval inspection failed.");
    } finally {
      setSearching(false);
    }
  };

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-2xl font-semibold tracking-tight">Local MCP Connect & Inspector</h1>
          <p className="text-sm text-muted-foreground">
            Connect Claude Desktop, Cursor, Windsurf, or VS Code to your 18-tool local MCP server.
          </p>
        </div>
        <Badge variant={localHealth?.status === "ok" ? "success" : "secondary"}>
          {localHealth?.status === "ok" ? "Local MCP Running" : "Sidecar Offline"}
        </Badge>
      </div>

      <Card>
        <CardHeader className="pb-2">
          <CardTitle className="text-base">Active MCP Scope (`selected_mcp_courses`)</CardTitle>
          <CardDescription>
            When your AI asks without specifying a course, StudyOS searches only these courses.
          </CardDescription>
        </CardHeader>
        <CardContent className="flex flex-wrap gap-2">
          {selectedCourses.length === 0 ? (
            <span className="text-xs text-muted-foreground">
              No courses selected yet. Add subjects from Semester Catalog.
            </span>
          ) : (
            selectedCourses.map((c) => (
              <Badge key={c.course_id} variant="outline">
                {c.course_code} — {c.course_title}
              </Badge>
            ))
          )}
        </CardContent>
      </Card>

      <Alert variant="default">
        <div className="flex items-start gap-2 text-xs">
          <ShieldAlert className="h-4 w-4 shrink-0 mt-0.5" />
          <span>
            <strong>Client Compatibility:</strong> Local desktop AI apps (Claude Desktop, Cursor,
            Windsurf, VS Code, Antigravity) connect directly via <code>stdio</code> or{" "}
            <code>{mcpHttpUrl}</code>. Cloud browser apps (such as web ChatGPT or Claude.ai) cannot
            reach <code>127.0.0.1</code> directly without an opt-in HTTPS tunnel or hosted Remote
            StudyOS server.
          </span>
        </div>
      </Alert>

      <div className="grid gap-4 md:grid-cols-2">
        <Card>
          <CardHeader className="pb-2">
            <div className="flex items-center justify-between">
              <CardTitle className="text-base">Claude Desktop / Cursor (`stdio`)</CardTitle>
              <Button
                size="sm"
                variant="outline"
                onClick={() => void handleCopy("stdio", stdioSnippet)}
              >
                {copiedKey === "stdio" ? <Check className="h-3.5 w-3.5" /> : <Copy className="h-3.5 w-3.5" />}
                {copiedKey === "stdio" ? "Copied" : "Copy"}
              </Button>
            </div>
          </CardHeader>
          <CardContent>
            <pre className="rounded bg-muted p-3 text-xs overflow-x-auto">{stdioSnippet}</pre>
          </CardContent>
        </Card>

        <Card>
          <CardHeader className="pb-2">
            <div className="flex items-center justify-between">
              <CardTitle className="text-base">Streamable HTTP (`127.0.0.1`)</CardTitle>
              <Button
                size="sm"
                variant="outline"
                onClick={() => void handleCopy("http", httpSnippet)}
              >
                {copiedKey === "http" ? <Check className="h-3.5 w-3.5" /> : <Copy className="h-3.5 w-3.5" />}
                {copiedKey === "http" ? "Copied" : "Copy"}
              </Button>
            </div>
          </CardHeader>
          <CardContent>
            <pre className="rounded bg-muted p-3 text-xs overflow-x-auto">{httpSnippet}</pre>
          </CardContent>
        </Card>
      </div>

      <Card>
        <CardHeader className="pb-2">
          <div className="flex items-center justify-between gap-2">
            <div>
              <CardTitle className="text-base">Exam Prep Prompt for Claude / ChatGPT</CardTitle>
              <CardDescription>
                Paste this into your AI client once connected — it will call StudyOS syllabus,
                lecture note, and PYQ tools automatically.
              </CardDescription>
            </div>
            <Button
              size="sm"
              variant="outline"
              onClick={() => void handleCopy("prompt", examPrepPrompt)}
            >
              {copiedKey === "prompt" ? <Check className="h-3.5 w-3.5" /> : <Copy className="h-3.5 w-3.5" />}
              {copiedKey === "prompt" ? "Copied" : "Copy Prompt"}
            </Button>
          </div>
        </CardHeader>
        <CardContent>
          <p className="rounded bg-muted p-3 text-xs leading-relaxed">{examPrepPrompt}</p>
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle className="text-lg">Local Dual-Provenance Retrieval Inspector</CardTitle>
          <CardDescription>
            Verify exactly what chunks and citations StudyOS returns to your AI client.
          </CardDescription>
        </CardHeader>
        <CardContent className="space-y-4">
          {error && <Alert variant="destructive">{error}</Alert>}
          <form onSubmit={handleInspect} className="flex flex-wrap gap-2">
            <Input
              className="flex-1 min-w-[240px]"
              placeholder="e.g. Compare stack and queue from university notes with my personal notes"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
            />
            <select
              aria-label="Inspector source"
              className="rounded-md border border-border bg-background px-3 py-2 text-sm"
              value={source}
              onChange={(e) => setSource(e.target.value as KnowledgeSource)}
            >
              <option value="both">Both Sources</option>
              <option value="shared">University Packages Only</option>
              <option value="local">Personal Notes Only</option>
            </select>
            <Button type="submit" disabled={searching}>
              <Search className="h-3.5 w-3.5" />
              {searching ? "Searching..." : "Run Query"}
            </Button>
          </form>

          {inspectRes && (
            <div className="space-y-3">
              {inspectRes.results.map((item) => (
                <div key={item.chunk_id} className="rounded-md border border-border p-3 space-y-1.5">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex items-center gap-2">
                      <Badge
                        variant={item.knowledge_source === "local" ? "secondary" : "default"}
                      >
                        {item.knowledge_source === "local"
                          ? "Personal Local (Private)"
                          : "Shared University Library"}
                      </Badge>
                      <span className="text-xs font-medium">
                        {item.citation.course.code} · {item.citation.document_title}
                      </span>
                    </div>
                    <span className="text-[11px] text-muted-foreground">
                      {item.citation.slide_number
                        ? `Slide ${item.citation.slide_number}`
                        : item.citation.page_number
                          ? `Page ${item.citation.page_number}`
                          : "Note"}
                      {item.citation.contributor_name ? ` · ${item.citation.contributor_name}` : ""}
                    </span>
                  </div>
                  <p className="text-sm">{item.text}</p>
                </div>
              ))}
            </div>
          )}
        </CardContent>
      </Card>
    </div>
  );
}
