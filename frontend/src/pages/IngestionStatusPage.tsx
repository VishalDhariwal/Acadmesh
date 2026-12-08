import { useEffect, useState } from "react";
import { RefreshCw, RotateCcw } from "lucide-react";
import { api, ApiError } from "@/api/client";
import { Alert } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Select } from "@/components/ui/input";
import type { ProcessingJob } from "@/types/api";

const STATUS_BADGE: Record<string, "default" | "secondary" | "success" | "warning" | "destructive"> = {
  completed: "success",
  failed: "destructive",
  queued: "secondary",
  uploaded: "secondary",
  extracting: "warning",
  structuring: "warning",
  chunking: "warning",
  embedding: "warning",
  indexing: "warning",
};

export function IngestionStatusPage() {
  const [jobs, setJobs] = useState<ProcessingJob[]>([]);
  const [statusFilter, setStatusFilter] = useState("");
  const [autoRefresh, setAutoRefresh] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const loadJobs = async () => {
    try {
      const list = await api.listIngestionJobs(statusFilter ? { status: statusFilter } : undefined);
      setJobs(list);
      setError(null);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to load ingestion jobs");
    }
  };

  useEffect(() => {
    loadJobs();
  }, [statusFilter]);

  useEffect(() => {
    if (!autoRefresh) return;
    const timer = setInterval(loadJobs, 3000);
    return () => clearInterval(timer);
  }, [autoRefresh, statusFilter]);

  return (
    <div className="space-y-6">
      <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
        <div>
          <h1 className="text-2xl font-semibold tracking-tight">Ingestion Status</h1>
          <p className="text-sm text-muted-foreground">
            Monitor background worker stages (Extracting → Structuring → Chunking → Embedding → Indexing).
          </p>
        </div>
        <div className="flex items-center gap-3">
          <label className="flex items-center gap-1.5 text-xs text-muted-foreground">
            <input
              type="checkbox"
              checked={autoRefresh}
              onChange={(e) => setAutoRefresh(e.target.checked)}
            />
            Auto-poll (3s)
          </label>
          <Select
            className="w-40 h-8 text-xs"
            value={statusFilter}
            onChange={(e) => setStatusFilter(e.target.value)}
          >
            <option value="">All statuses</option>
            <option value="queued">queued</option>
            <option value="extracting">extracting</option>
            <option value="structuring">structuring</option>
            <option value="chunking">chunking</option>
            <option value="embedding">embedding</option>
            <option value="indexing">indexing</option>
            <option value="completed">completed</option>
            <option value="failed">failed</option>
          </Select>
          <Button variant="outline" size="sm" onClick={loadJobs}>
            <RefreshCw className="h-3.5 w-3.5" /> Refresh
          </Button>
        </div>
      </div>

      {error && <Alert variant="destructive">{error}</Alert>}

      <Card>
        <CardHeader>
          <CardTitle>Processing Queue ({jobs.length})</CardTitle>
          <CardDescription>
            Worker runs via PostgreSQL SKIP LOCKED (`python -m app.worker`)
          </CardDescription>
        </CardHeader>
        <CardContent>
          {jobs.length === 0 ? (
            <p className="text-sm text-muted-foreground">No ingestion jobs match this filter.</p>
          ) : (
            <div className="overflow-x-auto">
              <table className="w-full text-sm">
                <thead>
                  <tr className="border-b border-border text-left text-xs text-muted-foreground">
                    <th className="py-2 pr-3">Document</th>
                    <th className="py-2 pr-3">Stage</th>
                    <th className="py-2 pr-3">Attempts</th>
                    <th className="py-2 pr-3">Metrics / Error</th>
                    <th className="py-2 text-right">Actions</th>
                  </tr>
                </thead>
                <tbody>
                  {jobs.map((job) => (
                    <tr key={job.id} className="border-b border-border/60 last:border-0">
                      <td className="py-2.5 pr-3 font-medium">
                        {job.document_title || job.document_id}
                      </td>
                      <td className="py-2.5 pr-3">
                        <Badge variant={STATUS_BADGE[job.status] || "outline"}>{job.status}</Badge>
                      </td>
                      <td className="py-2.5 pr-3 text-xs text-muted-foreground">
                        {job.attempt_count}/{job.max_attempts}
                      </td>
                      <td className="py-2.5 pr-3 text-xs">
                        {job.status === "failed" ? (
                          <span className="text-red-700">
                            [{job.error_stage}] {job.error_message}
                          </span>
                        ) : job.metrics_json && Object.keys(job.metrics_json).length > 0 ? (
                          <span className="text-muted-foreground">
                            {String(job.metrics_json.chunks_indexed ?? 0)} chunks ·{" "}
                            {String(job.metrics_json.assets_extracted ?? 0)} assets ·{" "}
                            {String(job.metrics_json.total_ms ?? 0)} ms
                          </span>
                        ) : (
                          <span className="text-muted-foreground">Waiting for worker…</span>
                        )}
                      </td>
                      <td className="py-2.5 text-right">
                        {job.status === "failed" && (
                          <Button
                            variant="outline"
                            size="sm"
                            onClick={async () => {
                              await api.retryIngestionJob(job.id);
                              await loadJobs();
                            }}
                          >
                            <RotateCcw className="h-3.5 w-3.5" /> Retry
                          </Button>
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
    </div>
  );
}
