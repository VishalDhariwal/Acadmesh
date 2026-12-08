import React, { useEffect, useState } from "react";
import { Plus, Trash2 } from "lucide-react";
import { api, ApiError } from "@/api/client";
import { useAuth } from "@/app/auth-context";
import { Alert } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input, Label, Select } from "@/components/ui/input";
import type { AcademicProgram, AcademicYear, Semester, University } from "@/types/api";

export function AcademicStructurePage() {
  const { hasAnyRole } = useAuth();
  const isAdmin = hasAnyRole("super_admin", "admin");

  const [university, setUniversity] = useState<University | null>(null);
  const [programs, setPrograms] = useState<AcademicProgram[]>([]);
  const [years, setYears] = useState<AcademicYear[]>([]);
  const [semesters, setSemesters] = useState<Semester[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const [uniName, setUniName] = useState("");
  const [uniDomains, setUniDomains] = useState("");

  const [progName, setProgName] = useState("");
  const [progCode, setProgCode] = useState("");
  const [progDegree, setProgDegree] = useState("B.Tech");

  const [yearLabel, setYearLabel] = useState("");
  const [yearCurrent, setYearCurrent] = useState(true);

  const [semProgId, setSemProgId] = useState("");
  const [semYearId, setSemYearId] = useState("");
  const [semNumber, setSemNumber] = useState("5");
  const [semLabel, setSemLabel] = useState("Semester 5");

  const loadAll = async () => {
    try {
      const [u, p, y, s] = await Promise.all([
        api.getUniversity(),
        api.listPrograms(),
        api.listAcademicYears(),
        api.listSemesters(),
      ]);
      setUniversity(u);
      setUniName(u.name);
      setUniDomains(u.email_domains.join(", "));
      setPrograms(p);
      setYears(y);
      setSemesters(s);
      if (!semProgId && p[0]) setSemProgId(p[0].id);
      if (!semYearId && y[0]) setSemYearId(y[0].id);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to load university structure");
    }
  };

  useEffect(() => {
    loadAll();
  }, []);

  const handleSaveUniversity = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    setNotice(null);
    try {
      const domains = uniDomains
        .split(",")
        .map((d) => d.trim())
        .filter(Boolean);
      const updated = await api.updateUniversity({ name: uniName, email_domains: domains });
      setUniversity(updated);
      setNotice("University settings updated.");
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to update university");
    }
  };

  const handleCreateProgram = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    try {
      await api.createProgram({
        name: progName,
        code: progCode,
        degree_type: progDegree,
        duration_years: 4,
      });
      setProgName("");
      setProgCode("");
      await loadAll();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to create program");
    }
  };

  const handleCreateYear = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    try {
      await api.createAcademicYear({ label: yearLabel, is_current: yearCurrent });
      setYearLabel("");
      await loadAll();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to create academic year");
    }
  };

  const handleCreateSemester = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    try {
      await api.createSemester({
        program_id: semProgId,
        academic_year_id: semYearId,
        number: Number(semNumber),
        label: semLabel,
      });
      await loadAll();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to create semester");
    }
  };

  const programMap = Object.fromEntries(programs.map((p) => [p.id, p]));
  const yearMap = Object.fromEntries(years.map((y) => [y.id, y]));

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-2xl font-semibold tracking-tight">University Academic Structure</h1>
        <p className="text-sm text-muted-foreground">
          Configure University → Academic Program → Academic Year → Semester hierarchy.
        </p>
      </div>

      {error && <Alert variant="destructive">{error}</Alert>}
      {notice && <Alert>{notice}</Alert>}

      <Card>
        <CardHeader>
          <CardTitle>University Profile</CardTitle>
          <CardDescription>Single shared university tenant ({university?.slug})</CardDescription>
        </CardHeader>
        <CardContent>
          <form onSubmit={handleSaveUniversity} className="grid gap-4 md:grid-cols-3 items-end">
            <div className="space-y-1.5">
              <Label>University Name</Label>
              <Input
                value={uniName}
                onChange={(e) => setUniName(e.target.value)}
                disabled={!isAdmin}
              />
            </div>
            <div className="space-y-1.5">
              <Label>Allowed Email Domains (comma-separated, optional)</Label>
              <Input
                value={uniDomains}
                placeholder="bennett.edu.in"
                onChange={(e) => setUniDomains(e.target.value)}
                disabled={!isAdmin}
              />
            </div>
            {isAdmin && <Button type="submit">Save University</Button>}
          </form>
        </CardContent>
      </Card>

      <div className="grid gap-6 lg:grid-cols-2">
        <Card>
          <CardHeader>
            <CardTitle>Academic Programs</CardTitle>
            <CardDescription>e.g. B.Tech CSE, BCA, MBA</CardDescription>
          </CardHeader>
          <CardContent className="space-y-4">
            {isAdmin && (
              <form onSubmit={handleCreateProgram} className="grid gap-2 sm:grid-cols-4">
                <Input
                  placeholder="Code (BTECH-CSE)"
                  required
                  value={progCode}
                  onChange={(e) => setProgCode(e.target.value)}
                />
                <Input
                  className="sm:col-span-2"
                  placeholder="Program Name"
                  required
                  value={progName}
                  onChange={(e) => setProgName(e.target.value)}
                />
                <Button type="submit" size="sm">
                  <Plus className="h-3.5 w-3.5" /> Add
                </Button>
                <Input
                  className="sm:col-span-4"
                  placeholder="Degree Type (e.g. B.Tech)"
                  value={progDegree}
                  onChange={(e) => setProgDegree(e.target.value)}
                />
              </form>
            )}
            <div className="divide-y divide-border">
              {programs.map((p) => (
                <div key={p.id} className="py-2.5 flex items-center justify-between text-sm">
                  <div>
                    <span className="font-medium">{p.name}</span>{" "}
                    <Badge variant="secondary">{p.code}</Badge>
                  </div>
                  {isAdmin && (
                    <Button
                      variant="ghost"
                      size="icon"
                      onClick={async () => {
                        await api.deleteProgram(p.id);
                        await loadAll();
                      }}
                    >
                      <Trash2 className="h-4 w-4 text-muted-foreground" />
                    </Button>
                  )}
                </div>
              ))}
              {programs.length === 0 && (
                <p className="text-sm text-muted-foreground py-2">No academic programs yet.</p>
              )}
            </div>
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <CardTitle>Academic Years</CardTitle>
            <CardDescription>e.g. 2026-27</CardDescription>
          </CardHeader>
          <CardContent className="space-y-4">
            {isAdmin && (
              <form onSubmit={handleCreateYear} className="flex gap-2 items-center">
                <Input
                  placeholder="Label (e.g. 2026-27)"
                  required
                  value={yearLabel}
                  onChange={(e) => setYearLabel(e.target.value)}
                />
                <label className="flex items-center gap-1.5 text-xs whitespace-nowrap">
                  <input
                    type="checkbox"
                    checked={yearCurrent}
                    onChange={(e) => setYearCurrent(e.target.checked)}
                  />
                  Current
                </label>
                <Button type="submit" size="sm">
                  <Plus className="h-3.5 w-3.5" /> Add
                </Button>
              </form>
            )}
            <div className="divide-y divide-border">
              {years.map((y) => (
                <div key={y.id} className="py-2.5 flex items-center justify-between text-sm">
                  <span className="font-medium">{y.label}</span>
                  {y.is_current && <Badge variant="success">Current</Badge>}
                </div>
              ))}
              {years.length === 0 && (
                <p className="text-sm text-muted-foreground py-2">No academic years yet.</p>
              )}
            </div>
          </CardContent>
        </Card>
      </div>

      <Card>
        <CardHeader>
          <CardTitle>Semesters</CardTitle>
          <CardDescription>Link semesters to a program and academic year</CardDescription>
        </CardHeader>
        <CardContent className="space-y-4">
          {isAdmin && (
            <form onSubmit={handleCreateSemester} className="grid gap-2 md:grid-cols-5">
              <Select value={semProgId} onChange={(e) => setSemProgId(e.target.value)} required>
                <option value="">Select Program</option>
                {programs.map((p) => (
                  <option key={p.id} value={p.id}>
                    {p.code}
                  </option>
                ))}
              </Select>
              <Select value={semYearId} onChange={(e) => setSemYearId(e.target.value)} required>
                <option value="">Select Academic Year</option>
                {years.map((y) => (
                  <option key={y.id} value={y.id}>
                    {y.label}
                  </option>
                ))}
              </Select>
              <Input
                type="number"
                min={1}
                max={16}
                value={semNumber}
                onChange={(e) => setSemNumber(e.target.value)}
                placeholder="Number"
                required
              />
              <Input
                value={semLabel}
                onChange={(e) => setSemLabel(e.target.value)}
                placeholder="Semester 5"
                required
              />
              <Button type="submit">
                <Plus className="h-4 w-4" /> Add Semester
              </Button>
            </form>
          )}
          <div className="divide-y divide-border">
            {semesters.map((s) => (
              <div key={s.id} className="py-2.5 flex items-center justify-between text-sm">
                <div>
                  <span className="font-medium">{s.label}</span>{" "}
                  <span className="text-muted-foreground">
                    · {programMap[s.program_id]?.code || "Program"} ·{" "}
                    {yearMap[s.academic_year_id]?.label || "Year"}
                  </span>
                </div>
                <Badge variant="outline">Sem {s.number}</Badge>
              </div>
            ))}
            {semesters.length === 0 && (
              <p className="text-sm text-muted-foreground py-2">No semesters defined yet.</p>
            )}
          </div>
        </CardContent>
      </Card>
    </div>
  );
}
