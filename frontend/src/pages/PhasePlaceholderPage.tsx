import { Badge } from "@/components/ui/badge";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";

export function PhasePlaceholderPage({
  title,
  phase,
  description,
}: {
  title: string;
  phase: string;
  description: string;
}) {
  return (
    <div className="space-y-6">
      <div className="flex items-center gap-3">
        <h1 className="text-2xl font-semibold tracking-tight">{title}</h1>
        <Badge variant="secondary">{phase}</Badge>
      </div>
      <Card>
        <CardHeader>
          <CardTitle>Scheduled in {phase}</CardTitle>
          <CardDescription>{description}</CardDescription>
        </CardHeader>
        <CardContent className="text-sm text-muted-foreground">
          The underlying PostgreSQL schema and core tables for this module are already provisioned via
          Alembic migrations in Phase 1. Endpoints and worker/MCP UI controls will activate in {phase}.
        </CardContent>
      </Card>
    </div>
  );
}
