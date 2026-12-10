import React, { useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";
import { ArrowRight, GraduationCap } from "lucide-react";
import { ApiError, localApi } from "@/api/client";
import { useRuntime } from "@/app/runtime-context";
import { Alert } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input, Label } from "@/components/ui/input";
import type { StudyOSCatalogTree } from "@/types/api";

export function DesktopOnboardingWizard({
  onComplete,
}: {
  onComplete?: () => void;
}) {
  const navigate = useNavigate();
  const { sidecarUrl, catalogUrl, localProfile, setLocalProfileState } = useRuntime();
  const [tree, setTree] = useState<StudyOSCatalogTree | null>(null);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const [studentName, setStudentName] = useState(localProfile?.student_name || "");
  const [studentEmail, setStudentEmail] = useState(localProfile?.student_email || "");
  const [universitySlug, setUniversitySlug] = useState(
    localProfile?.university_slug || "example-university",
  );
  const [universityName, setUniversityName] = useState(
    localProfile?.university_name || "Example University",
  );
  const [academicYear, setAcademicYear] = useState(
    localProfile?.academic_year_label || "2026-27",
  );

  useEffect(() => {
    localApi
      .getCatalogTree(sidecarUrl, catalogUrl || undefined)
      .then((data) => {
        setTree(data);
        const firstUni = data.universities[0];
        if (firstUni && !localProfile?.university_slug) {
          setUniversitySlug(firstUni.slug);
          setUniversityName(firstUni.name);
        }
      })
      .catch(() => setTree(null));
  }, [sidecarUrl, catalogUrl]);

  const handleSave = async (e: React.FormEvent) => {
    e.preventDefault();
    setSaving(true);
    setError(null);
    try {
      const matchedUni = tree?.universities.find((u) => u.slug === universitySlug);
      const defaultProg = matchedUni?.programs[0];
      const defaultBranch = defaultProg?.branches[0];
      const defaultYear = defaultProg?.academic_years[0];
      const defaultSem = defaultYear?.semesters[0];

      const saved = await localApi.saveProfile(sidecarUrl, {
        student_name: studentName.trim() || "Student",
        student_email: studentEmail.trim() || undefined,
        university_slug: universitySlug.trim() || "example-university",
        university_name: universityName.trim() || "Example University",
        program_code: localProfile?.program_code || defaultProg?.code || "BTECH",
        program_name: localProfile?.program_name || defaultProg?.name || "B.Tech",
        degree_type: localProfile?.degree_type || defaultProg?.degree_type || "B.Tech",
        branch_code: localProfile?.branch_code || defaultBranch?.code || "CSE",
        branch_name:
          localProfile?.branch_name ||
          defaultBranch?.name ||
          "Computer Science and Engineering",
        admission_batch_year: localProfile?.admission_batch_year || 2025,
        academic_year_label: academicYear.trim() || "2026-27",
        current_semester_number:
          localProfile?.current_semester_number || defaultSem?.number || 3,
        onboarding_completed: true,
      });
      setLocalProfileState(saved);
      if (onComplete) {
        onComplete();
      } else {
        navigate("/");
      }
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to save onboarding profile.");
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="min-h-screen bg-background flex items-center justify-center p-6">
      <Card className="w-full max-w-lg">
        <CardHeader>
          <div className="flex items-center gap-2.5 mb-1">
            <div className="h-9 w-9 rounded-md bg-primary text-primary-foreground flex items-center justify-center">
              <GraduationCap className="h-5 w-5" />
            </div>
            <div>
              <CardTitle>Welcome to StudyOS Desktop</CardTitle>
              <CardDescription>
                Quick setup — no server login required. Download teacher courses or upload your own
                notes, then connect Claude or ChatGPT via MCP.
              </CardDescription>
            </div>
          </div>
        </CardHeader>
        <CardContent>
          {error && (
            <Alert variant="destructive" className="mb-4">
              {error}
            </Alert>
          )}
          <form noValidate onSubmit={handleSave} className="space-y-4">
            <div>
              <Label htmlFor="onb-name">Your Name</Label>
              <Input
                id="onb-name"
                placeholder="e.g., Rahul Sharma"
                value={studentName}
                onChange={(e) => setStudentName(e.target.value)}
              />
            </div>

            <div>
              <Label htmlFor="onb-email">Email</Label>
              <Input
                id="onb-email"
                type="email"
                placeholder="e.g., rahul@example.edu"
                value={studentEmail}
                onChange={(e) => setStudentEmail(e.target.value)}
              />
            </div>

            <div>
              <Label htmlFor="onb-university">University</Label>
              {tree && tree.universities.length > 0 ? (
                <select
                  id="onb-university"
                  className="mt-1 w-full rounded-md border border-border bg-background px-3 py-2 text-sm"
                  value={universitySlug}
                  onChange={(e) => {
                    const u = tree.universities.find((x) => x.slug === e.target.value);
                    if (u) {
                      setUniversitySlug(u.slug);
                      setUniversityName(u.name);
                    }
                  }}
                >
                  {tree.universities.map((u) => (
                    <option key={u.slug} value={u.slug}>
                      {u.name}
                    </option>
                  ))}
                </select>
              ) : (
                <Input
                  id="onb-university"
                  placeholder="Example University"
                  value={universityName}
                  onChange={(e) => {
                    setUniversityName(e.target.value);
                    setUniversitySlug(
                      e.target.value.toLowerCase().replace(/[^a-z0-9]+/g, "-") ||
                        "example-university",
                    );
                  }}
                />
              )}
            </div>

            <div>
              <Label htmlFor="onb-year">Year</Label>
              <Input
                id="onb-year"
                placeholder="e.g., 2026-27"
                value={academicYear}
                onChange={(e) => setAcademicYear(e.target.value)}
              />
            </div>

            <div className="pt-2 flex items-center justify-end">
              <Button type="submit" disabled={saving} className="w-full sm:w-auto">
                {saving ? "Saving..." : "Continue to My Subjects"}
                <ArrowRight className="h-4 w-4" />
              </Button>
            </div>
          </form>
        </CardContent>
      </Card>
    </div>
  );
}
