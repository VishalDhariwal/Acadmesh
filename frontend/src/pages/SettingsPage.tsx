import { useEffect, useState } from "react";
import { api, ApiError } from "@/api/client";
import { Alert } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import type { SystemSettings } from "@/types/api";

export function SettingsPage() {
  const [settings, setSettings] = useState<SystemSettings | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    api
      .getSystemSettings()
      .then(setSettings)
      .catch((err) => setError(err instanceof ApiError ? err.message : "Failed to load settings"));
  }, []);

  if (error) return <Alert variant="destructive">{error}</Alert>;
  if (!settings) return <p className="text-sm text-muted-foreground">Loading settings...</p>;

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-2xl font-semibold tracking-tight">System Settings</h1>
        <p className="text-sm text-muted-foreground">
          Environment-driven configuration for storage, embeddings, and retrieval.
        </p>
      </div>

      <div className="grid gap-4 md:grid-cols-2">
        <Card>
          <CardHeader>
            <CardTitle>Runtime & Storage</CardTitle>
            <CardDescription>Pluggable FileStorageBackend configuration</CardDescription>
          </CardHeader>
          <CardContent className="space-y-2 text-sm">
            <div className="flex justify-between">
              <span className="text-muted-foreground">Environment</span>
              <Badge variant="outline">{settings.app_env}</Badge>
            </div>
            <div className="flex justify-between">
              <span className="text-muted-foreground">Storage Backend</span>
              <Badge variant="secondary">{settings.storage_backend}</Badge>
            </div>
            <div className="flex justify-between">
              <span className="text-muted-foreground">Max Upload Size</span>
              <span className="font-medium">{settings.max_upload_mb} MB</span>
            </div>
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <CardTitle>Embedding & Reranking</CardTitle>
            <CardDescription>Model-agnostic dimension configuration</CardDescription>
          </CardHeader>
          <CardContent className="space-y-2 text-sm">
            <div className="flex justify-between">
              <span className="text-muted-foreground">Active Model</span>
              <span className="font-medium">{settings.embedding_model_name}</span>
            </div>
            <div className="flex justify-between">
              <span className="text-muted-foreground">Vector Dimension</span>
              <Badge variant="outline">{settings.embedding_dimension}</Badge>
            </div>
            <div className="flex justify-between">
              <span className="text-muted-foreground">Normalize / Pipeline</span>
              <span className="font-medium">
                {settings.embedding_normalize !== false ? "L2 Normalized" : "Raw"} · v
                {settings.pipeline_version || "1.0.0"}
              </span>
            </div>
            <div className="flex justify-between">
              <span className="text-muted-foreground">Reranker</span>
              <Badge variant={settings.reranker_enabled ? "success" : "secondary"}>
                {settings.reranker_enabled ? settings.reranker_model_name : "Disabled"}
              </Badge>
            </div>
          </CardContent>
        </Card>
      </div>

      <Card>
        <CardHeader>
          <CardTitle>Registered Database Embedding Models</CardTitle>
        </CardHeader>
        <CardContent>
          <div className="divide-y divide-border text-sm">
            {settings.active_db_embedding_models.map((m) => (
              <div key={m.id} className="py-2.5 flex items-center justify-between">
                <div>
                  <span className="font-medium">{m.model_name}</span>{" "}
                  <span className="text-muted-foreground">
                    ({m.provider} · {m.version} · {m.dimension}d)
                  </span>
                </div>
                <Badge variant={m.is_active ? "success" : "outline"}>
                  {m.is_active ? "Active" : "Inactive"}
                </Badge>
              </div>
            ))}
          </div>
        </CardContent>
      </Card>
    </div>
  );
}
