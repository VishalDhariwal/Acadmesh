import React, { useEffect, useState } from "react";
import { RefreshCw, Save, UserCog } from "lucide-react";
import { api, ApiError } from "@/api/client";
import { useAuth } from "@/app/auth-context";
import { Alert } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input, Label, Select } from "@/components/ui/input";
import type { AcademicProgram, AcademicYear, KnowledgeSource, StudentProfile } from "@/types/api";

export function ProfilePage() {
  const { refreshUser } = useAuth();
  const [profile, setProfile] = useState<StudentProfile | null>(null);
  const [programs, setPrograms] = useState<AcademicProgram[]>([]);
  const [years, setYears] = useState<AcademicYear[]>([]);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const [fullName, setFullName] = useState("");
  const [rollNo, setRollNo] = useState("");
  const [programId, setProgramId] = useState("");
  const [admissionBatch, setAdmissionBatch] = useState("");
  const [academicYearId, setAcademicYearId] = useState("");
  const [yearOfStudy, setYearOfStudy] = useState("");
  const [semesterNumber, setSemesterNumber] = useState("");
  const [preferredSource, setPreferredSource] = useState<KnowledgeSource>("shared");

  const syncForm = (p: StudentProfile) => {
    setProfile(p);
    setFullName(p.user.full_name);
    setRollNo(p.user.student_roll_no || "");
    setProgramId(p.user.program_id || "");
    setAdmissionBatch(
      p.user.admission_batch_year !== null && p.user.admission_batch_year !== undefined
        ? String(p.user.admission_batch_year)
        : "",
    );
    setAcademicYearId(p.user.current_academic_year_id || "");
    setYearOfStudy(
      p.user.current_year_of_study !== null && p.user.current_year_of_study !== undefined
        ? String(p.user.current_year_of_study)
        : "",
    );
    setSemesterNumber(
      p.user.current_semester_number !== null && p.user.current_semester_number !== undefined
        ? String(p.user.current_semester_number)
        : "",
    );
    setPreferredSource(p.user.preferred_knowledge_source || "shared");
  };

  useEffect(() => {
    Promise.all([api.getProfile(), api.listPrograms(), api.listAcademicYears()])
      .then(([prof, progs, yrs]) => {
        syncForm(prof);
        setPrograms(progs);
        setYears(yrs);
      })
      .catch((err) => setError(err instanceof ApiError ? err.message : "Failed to load profile"))
      .finally(() => setLoading(false));
  }, []);

  const handleSave = async (e: React.FormEvent, recompute = false) => {
    e.preventDefault();
    setError(null);
    setNotice(null);
    setSaving(true);
    try {
      const batchVal = admissionBatch.trim() ? Number(admissionBatch) : null;
      const yearVal = !recompute && yearOfStudy.trim() ? Number(yearOfStudy) : undefined;
      const semVal = !recompute && semesterNumber.trim() ? Number(semesterNumber) : undefined;
      const updated = await api.updateProfile({
        full_name: fullName.trim() || undefined,
        student_roll_no: rollNo.trim() || null,
        program_id: programId || null,
        admission_batch_year: batchVal && !Number.isNaN(batchVal) ? batchVal : null,
        current_academic_year_id: academicYearId || null,
        ...(yearVal !== undefined && !Number.isNaN(yearVal)
          ? { current_year_of_study: yearVal }
          : {}),
        ...(semVal !== undefined && !Number.isNaN(semVal)
          ? { current_semester_number: semVal }
          : {}),
        preferred_knowledge_source: preferredSource,
        recompute_progression: recompute,
      });
      syncForm(updated);
      await refreshUser();
      setNotice(
        recompute
          ? "Academic progression recomputed from admission batch and session dates."
          : "Academic profile updated. Course discovery will default to your updated semester.",
      );
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to update profile");
    } finally {
      setSaving(false);
    }
  };

  if (loading) return <p className="text-sm text-muted-foreground">Loading academic profile...</p>;

  return (
    <div className="space-y-6">
      <div className="flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-between">
        <div>
          <h1 className="text-2xl font-semibold tracking-tight flex items-center gap-2">
            <UserCog className="h-5 w-5 text-primary" /> Academic Profile
          </h1>
          <p className="text-sm text-muted-foreground">
            Manage your academic program, admission batch, current semester, and preferred knowledge source.
          </p>
        </div>
        {profile && (
          <div className="flex flex-wrap gap-2">
            <Badge variant="outline">{profile.university_name}</Badge>
            {profile.program_code && <Badge variant="secondary">{profile.program_code}</Badge>}
            {profile.year_of_study_label && <Badge variant="secondary">{profile.year_of_study_label}</Badge>}
            {profile.user.current_semester_number && (
              <Badge variant="success">Semester {profile.user.current_semester_number}</Badge>
            )}
          </div>
        )}
      </div>

      {error && <Alert variant="destructive">{error}</Alert>}
      {notice && <Alert>{notice}</Alert>}

      <Card>
        <CardHeader>
          <CardTitle>Student Academic Classification</CardTitle>
          <CardDescription>
            Admission Batch tracks your cohort year (e.g. 2024), separate from your current year of study and active semester.
          </CardDescription>
        </CardHeader>
        <CardContent>
          <form onSubmit={(e) => handleSave(e, false)} className="grid gap-4 md:grid-cols-2">
            <div className="space-y-1.5">
              <Label htmlFor="profName">Full Name</Label>
              <Input
                id="profName"
                required
                value={fullName}
                onChange={(e) => setFullName(e.target.value)}
              />
            </div>

            <div className="space-y-1.5">
              <Label htmlFor="profRoll">Enrollment / Roll Number</Label>
              <Input
                id="profRoll"
                placeholder="E24CSEU0001"
                value={rollNo}
                onChange={(e) => setRollNo(e.target.value)}
              />
            </div>

            <div className="space-y-1.5">
              <Label htmlFor="profUniversity">University</Label>
              <Input id="profUniversity" disabled value={profile?.university_name || ""} />
            </div>

            <div className="space-y-1.5">
              <Label htmlFor="profProgram">Academic Program</Label>
              <Select
                id="profProgram"
                value={programId}
                onChange={(e) => setProgramId(e.target.value)}
              >
                <option value="">Unassigned</option>
                {programs.map((p) => (
                  <option key={p.id} value={p.id}>
                    {p.code} — {p.name}
                  </option>
                ))}
              </Select>
            </div>

            <div className="space-y-1.5">
              <Label htmlFor="profBatch">Admission Batch / Cohort Year</Label>
              <Input
                id="profBatch"
                type="number"
                min={1990}
                max={2100}
                placeholder="2024"
                value={admissionBatch}
                onChange={(e) => setAdmissionBatch(e.target.value)}
              />
            </div>

            <div className="space-y-1.5">
              <Label htmlFor="profAcadYear">Current Academic Session Year</Label>
              <Select
                id="profAcadYear"
                value={academicYearId}
                onChange={(e) => setAcademicYearId(e.target.value)}
              >
                <option value="">Select academic session</option>
                {years.map((y) => (
                  <option key={y.id} value={y.id}>
                    {y.label} {y.is_current ? "(Current)" : ""}
                  </option>
                ))}
              </Select>
            </div>

            <div className="space-y-1.5">
              <Label htmlFor="profStudyYear">
                Current Year of Study
                {profile?.computed_year_of_study
                  ? ` (Computed: Year ${profile.computed_year_of_study})`
                  : ""}
              </Label>
              <Input
                id="profStudyYear"
                type="number"
                min={1}
                max={10}
                placeholder="e.g. 3 for Third Year"
                value={yearOfStudy}
                onChange={(e) => setYearOfStudy(e.target.value)}
              />
            </div>

            <div className="space-y-1.5">
              <Label htmlFor="profSem">
                Current Semester
                {profile?.computed_semester_number
                  ? ` (Computed: Semester ${profile.computed_semester_number})`
                  : ""}
              </Label>
              <Input
                id="profSem"
                type="number"
                min={1}
                max={16}
                placeholder="e.g. 5 for Semester 5"
                value={semesterNumber}
                onChange={(e) => setSemesterNumber(e.target.value)}
              />
            </div>

            <div className="space-y-1.5 md:col-span-2">
              <Label htmlFor="profSource">Preferred Knowledge Source</Label>
              <Select
                id="profSource"
                value={preferredSource}
                onChange={(e) => setPreferredSource(e.target.value as KnowledgeSource)}
              >
                <option value="shared">Shared University Library</option>
                <option value="local">My Local Knowledge (requires local StudyOS runtime)</option>
                <option value="both">Both Sources (Shared + Local)</option>
              </Select>
            </div>

            <div className="md:col-span-2 flex flex-wrap items-center justify-between gap-2 pt-2">
              <Button
                type="button"
                variant="outline"
                disabled={saving}
                onClick={(e) => handleSave(e, true)}
              >
                <RefreshCw className="h-4 w-4" /> Recompute from Batch & Session
              </Button>
              <Button type="submit" disabled={saving}>
                <Save className="h-4 w-4" />
                {saving ? "Saving..." : "Save Profile"}
              </Button>
            </div>
          </form>
        </CardContent>
      </Card>
    </div>
  );
}
