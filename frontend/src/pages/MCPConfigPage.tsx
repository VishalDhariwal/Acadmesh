import React, { useEffect, useState } from "react";
import { Check, Copy, KeyRound, Plus, ShieldAlert, Trash2 } from "lucide-react";
import { api, ApiError } from "@/api/client";
import { Alert } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input, Label } from "@/components/ui/input";
import type { MCPTokenItem } from "@/types/api";

export function MCPConfigPage() {
  const [tokens, setTokens] = useState<MCPTokenItem[]>([]);
  const [name, setName] = useState("");
  const [expiresDays, setExpiresDays] = useState("90");
  const [createdRawToken, setCreatedRawToken] = useState<string | null>(null);
  const [copied, setCopied] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const apiBase = import.meta.env.VITE_API_BASE_URL || `${window.location.origin}/api/v1`;
  const mcpEndpoint = apiBase.replace(/\/api\/v1\/?$/, "") + "/mcp";

  const loadTokens = async () => {
    try {
      const list = await api.listMcpTokens();
      setTokens(list);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to load MCP tokens");
    }
  };

  useEffect(() => {
    loadTokens();
  }, []);

  const handleCreate = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    setCreatedRawToken(null);
    try {
      const res = await api.createMcpToken({
        name,
        scopes: ["mcp:read", "mcp:progress"],
        expires_in_days: Number(expiresDays) || 90,
      });
      setCreatedRawToken(res.raw_token);
      setName("");
      await loadTokens();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to create MCP token");
    }
  };

  const handleCopy = async (textToCopy: string) => {
    await navigator.clipboard.writeText(textToCopy);
    setCopied(true);
    setTimeout(() => setCopied(false), 2000);
  };

  const clientConfigSnippet = JSON.stringify(
    {
      mcpServers: {
        studyos: {
          type: "streamable-http",
          url: mcpEndpoint,
          headers: {
            Authorization: `Bearer ${createdRawToken || "<YOUR_STUDYOS_MCP_TOKEN>"}`,
          },
        },
      },
    },
    null,
    2,
  );

  const localStdioConfigSnippet = JSON.stringify(
    {
      mcpServers: {
        "studyos-local": {
          command: "python",
          args: ["-m", "app.cli", "local-mcp-stdio", "--kb-dir", "~/.studyos/local_kb"],
        },
      },
    },
    null,
    2,
  );

  const combinedBridgeSnippet = JSON.stringify(
    {
      mcpServers: {
        "studyos-combined": {
          command: "python",
          args: [
            "-m",
            "app.cli",
            "local-mcp-stdio",
            "--kb-dir",
            "~/.studyos/local_kb",
            "--shared-url",
            mcpEndpoint.replace(/\/mcp$/, ""),
            "--shared-token",
            createdRawToken || "<YOUR_STUDYOS_MCP_TOKEN>",
          ],
        },
      },
    },
    null,
    2,
  );

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-2xl font-semibold tracking-tight">MCP Configuration</h1>
        <p className="text-sm text-muted-foreground">
          Connect external AI applications (Claude, ChatGPT, Gemini CLI, Cursor) to StudyOS via Remote MCP (Streamable HTTP).
        </p>
      </div>

      {error && <Alert variant="destructive">{error}</Alert>}

      <Card>
        <CardHeader>
          <CardTitle>Remote MCP Endpoint</CardTitle>
          <CardDescription>
            Streamable HTTP transport with Bearer PAT and OAuth 2.1 + PKCE support
          </CardDescription>
        </CardHeader>
        <CardContent className="space-y-3 text-sm">
          <div className="flex flex-wrap items-center justify-between gap-2 rounded-md border border-border bg-muted/30 px-3 py-2">
            <code className="text-xs font-mono">{mcpEndpoint}</code>
            <Button variant="outline" size="sm" onClick={() => handleCopy(mcpEndpoint)}>
              {copied ? <Check className="h-3.5 w-3.5" /> : <Copy className="h-3.5 w-3.5" />}
              Copy URL
            </Button>
          </div>
          <p className="text-xs text-muted-foreground">
            Note: Some free-tier or mobile AI apps do not yet support custom Remote MCP servers. Desktop/IDE/CLI
            clients support Bearer tokens directly; web connectors can use OAuth 2.1 discovery at{" "}
            <code>/.well-known/oauth-protected-resource</code>.
          </p>
        </CardContent>
      </Card>

      {createdRawToken && (
        <Card className="border-amber-300 bg-amber-50/50">
          <CardHeader className="pb-2">
            <CardTitle className="flex items-center gap-2 text-amber-900">
              <ShieldAlert className="h-4 w-4" />
              Copy Your Personal Access Token Now
            </CardTitle>
            <CardDescription>
              For security, StudyOS stores only a SHA-256 hash and will not show this secret again.
            </CardDescription>
          </CardHeader>
          <CardContent className="flex flex-wrap items-center justify-between gap-2">
            <code className="text-xs font-mono break-all bg-card border border-border rounded px-2.5 py-1.5">
              {createdRawToken}
            </code>
            <Button size="sm" onClick={() => handleCopy(createdRawToken)}>
              <Copy className="h-3.5 w-3.5" /> Copy Token
            </Button>
          </CardContent>
        </Card>
      )}

      <div className="grid gap-6 lg:grid-cols-2">
        <Card>
          <CardHeader>
            <CardTitle>Generate MCP Access Token</CardTitle>
            <CardDescription>Create a revocable token scoped to your university courses</CardDescription>
          </CardHeader>
          <CardContent>
            <form onSubmit={handleCreate} className="space-y-4">
              <div className="space-y-1.5">
                <Label htmlFor="tokenName">Client / Device Name</Label>
                <Input
                  id="tokenName"
                  required
                  placeholder="e.g. Cursor Laptop / Gemini CLI"
                  value={name}
                  onChange={(e) => setName(e.target.value)}
                />
              </div>
              <div className="space-y-1.5">
                <Label htmlFor="tokenExpiry">Expiration (days)</Label>
                <Input
                  id="tokenExpiry"
                  type="number"
                  min={1}
                  max={365}
                  value={expiresDays}
                  onChange={(e) => setExpiresDays(e.target.value)}
                />
              </div>
              <Button type="submit">
                <Plus className="h-4 w-4" /> Generate Token
              </Button>
            </form>
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <CardTitle>Mode A: Remote Shared MCP Snippet</CardTitle>
            <CardDescription>
              Connect directly to the shared university library (source=&ldquo;shared&rdquo;)
            </CardDescription>
          </CardHeader>
          <CardContent className="space-y-3">
            <pre className="rounded-md border border-border bg-muted/40 p-3 text-xs overflow-x-auto font-mono">
              {clientConfigSnippet}
            </pre>
            <Button variant="outline" size="sm" onClick={() => handleCopy(clientConfigSnippet)}>
              <Copy className="h-3.5 w-3.5" /> Copy Config
            </Button>
          </CardContent>
        </Card>
      </div>

      <div className="grid gap-6 lg:grid-cols-2">
        <Card>
          <CardHeader>
            <CardTitle>Mode B: Private Local Knowledge MCP (stdio)</CardTitle>
            <CardDescription>
              Keep personal notes &amp; PDFs strictly private on your machine (source=&ldquo;local&rdquo;)
            </CardDescription>
          </CardHeader>
          <CardContent className="space-y-3">
            <pre className="rounded-md border border-border bg-muted/40 p-3 text-xs overflow-x-auto font-mono">
              {localStdioConfigSnippet}
            </pre>
            <Button
              variant="outline"
              size="sm"
              onClick={() => handleCopy(localStdioConfigSnippet)}
            >
              <Copy className="h-3.5 w-3.5" /> Copy Local Config
            </Button>
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <CardTitle>Mode C: Combined Local + Shared MCP Bridge</CardTitle>
            <CardDescription>
              Retrieve across both sources with preserved provenance (source=&ldquo;both&rdquo;)
            </CardDescription>
          </CardHeader>
          <CardContent className="space-y-3">
            <pre className="rounded-md border border-border bg-muted/40 p-3 text-xs overflow-x-auto font-mono">
              {combinedBridgeSnippet}
            </pre>
            <Button variant="outline" size="sm" onClick={() => handleCopy(combinedBridgeSnippet)}>
              <Copy className="h-3.5 w-3.5" /> Copy Combined Config
            </Button>
          </CardContent>
        </Card>
      </div>

      <Card>
        <CardHeader>
          <CardTitle>Your MCP Access Tokens ({tokens.length})</CardTitle>
        </CardHeader>
        <CardContent>
          {tokens.length === 0 ? (
            <p className="text-sm text-muted-foreground">No MCP tokens created yet.</p>
          ) : (
            <div className="divide-y divide-border text-sm">
              {tokens.map((t) => (
                <div key={t.id} className="py-3 flex items-center justify-between gap-4">
                  <div className="flex items-center gap-3">
                    <KeyRound className="h-4 w-4 text-muted-foreground shrink-0" />
                    <div>
                      <div className="font-medium flex items-center gap-2">
                        <span>{t.name}</span>
                        <code className="text-xs text-muted-foreground">{t.token_prefix}…</code>
                        <Badge variant={t.revoked_at ? "destructive" : "success"}>
                          {t.revoked_at ? "Revoked" : "Active"}
                        </Badge>
                      </div>
                      <div className="text-xs text-muted-foreground">
                        Scopes: {t.scopes.join(", ")}
                        {t.last_used_at
                          ? ` · Last used ${new Date(t.last_used_at).toLocaleString()}`
                          : " · Never used"}
                      </div>
                    </div>
                  </div>
                  {!t.revoked_at && (
                    <Button
                      variant="ghost"
                      size="icon"
                      title="Revoke token"
                      onClick={async () => {
                        await api.revokeMcpToken(t.id);
                        await loadTokens();
                      }}
                    >
                      <Trash2 className="h-4 w-4 text-destructive" />
                    </Button>
                  )}
                </div>
              ))}
            </div>
          )}
        </CardContent>
      </Card>
    </div>
  );
}
