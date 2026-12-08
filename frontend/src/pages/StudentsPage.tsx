import { useEffect, useState } from "react";
import { Search } from "lucide-react";
import { api, ApiError } from "@/api/client";
import { Alert } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import type { StudentSummary } from "@/types/api";

export function StudentsPage() {
  const [students, setStudents] = useState<StudentSummary[]>([]);
  const [search, setSearch] = useState("");
  const [error, setError] = useState<string | null>(null);

  const load = async (q?: string) => {
    try {
      const list = await api.listStudents(q);
      setStudents(list);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to load students");
    }
  };

  useEffect(() => {
    load();
  }, []);

  const toggleContributor = async (s: StudentSummary) => {
    const hasContrib = s.roles.includes("contributor");
    const next = hasContrib
      ? s.roles.filter((r) => r !== "contributor")
      : [...new Set([...s.roles, "contributor"])];
    try {
      await api.updateUserRoles(s.id, next.length ? next : ["student"]);
      await load(search);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to update roles");
    }
  };

  const toggleActive = async (s: StudentSummary) => {
    try {
      await api.updateUserStatus(s.id, !s.is_active);
      await load(search);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to update status");
    }
  };

  return (
    <div className="space-y-6">
      <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
        <div>
          <h1 className="text-2xl font-semibold tracking-tight">Student & User Management</h1>
          <p className="text-sm text-muted-foreground">
            Manage university student accounts, contributor privileges, and account status.
          </p>
        </div>
        <div className="relative">
          <Search className="h-4 w-4 absolute left-2.5 top-2.5 text-muted-foreground" />
          <Input
            className="pl-8 w-64"
            placeholder="Search name, email, roll no..."
            value={search}
            onChange={(e) => {
              setSearch(e.target.value);
              load(e.target.value);
            }}
          />
        </div>
      </div>

      {error && <Alert variant="destructive">{error}</Alert>}

      <Card>
        <CardHeader>
          <CardTitle>Registered Accounts ({students.length})</CardTitle>
          <CardDescription>Promote trusted students to contributors or suspend accounts</CardDescription>
        </CardHeader>
        <CardContent>
          <div className="overflow-x-auto">
            <table className="w-full text-sm">
              <thead>
                <tr className="border-b border-border text-left text-xs text-muted-foreground">
                  <th className="py-2 pr-3">Name</th>
                  <th className="py-2 pr-3">Email</th>
                  <th className="py-2 pr-3">Roles</th>
                  <th className="py-2 pr-3">Status</th>
                  <th className="py-2 text-right">Actions</th>
                </tr>
              </thead>
              <tbody>
                {students.map((s) => (
                  <tr key={s.id} className="border-b border-border/60 last:border-0">
                    <td className="py-2.5 pr-3 font-medium">
                      {s.full_name}
                      {s.student_roll_no && (
                        <span className="block text-xs text-muted-foreground">
                          {s.student_roll_no}
                        </span>
                      )}
                    </td>
                    <td className="py-2.5 pr-3 text-muted-foreground">{s.email}</td>
                    <td className="py-2.5 pr-3">
                      <div className="flex flex-wrap gap-1">
                        {s.roles.map((r) => (
                          <Badge key={r} variant="secondary">
                            {r}
                          </Badge>
                        ))}
                      </div>
                    </td>
                    <td className="py-2.5 pr-3">
                      <Badge variant={s.is_active ? "success" : "destructive"}>
                        {s.is_active ? "Active" : "Suspended"}
                      </Badge>
                    </td>
                    <td className="py-2.5 text-right space-x-2">
                      {!s.roles.includes("super_admin") && (
                        <>
                          <Button variant="outline" size="sm" onClick={() => toggleContributor(s)}>
                            {s.roles.includes("contributor")
                              ? "Remove Contributor"
                              : "Grant Contributor"}
                          </Button>
                          <Button variant="ghost" size="sm" onClick={() => toggleActive(s)}>
                            {s.is_active ? "Suspend" : "Activate"}
                          </Button>
                        </>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </CardContent>
      </Card>
    </div>
  );
}
