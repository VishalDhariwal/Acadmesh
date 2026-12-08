import React, { useEffect, useState } from "react";
import { GraduationCap } from "lucide-react";
import { Link, useNavigate } from "react-router-dom";
import { api, ApiError } from "@/api/client";
import { useAuth } from "@/app/auth-context";
import { Alert } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input, Label, Select } from "@/components/ui/input";
import type { AcademicOptions } from "@/types/api";

export function RegisterPage() {
  const { register } = useAuth();
  const navigate = useNavigate();
  const [options, setOptions] = useState<AcademicOptions | null>(null);
  const [fullName, setFullName] = useState("");
  const [email, setEmail] = useState("");
  const [rollNo, setRollNo] = useState("");
  const [programId, setProgramId] = useState("");
  const [admissionBatch, setAdmissionBatch] = useState("2024");
  const [academicYearId, setAcademicYearId] = useState("");
  const [yearOfStudy, setYearOfStudy] = useState("");
  const [semesterNumber, setSemesterNumber] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  useEffect(() => {
    api
      .getAcademicOptions()
      .then((opts) => {
        setOptions(opts);
        const curYear = opts.academic_years.find((y) => y.is_current) || opts.academic_years[0];
        if (curYear) setAcademicYearId(curYear.id);
        if (opts.programs[0]) setProgramId(opts.programs[0].id);
      })
      .catch(() => {
        // Optional academic options; manual fallback remains valid
      });
  }, []);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    setSubmitting(true);
    try {
      const batchVal = admissionBatch.trim() ? Number(admissionBatch) : null;
      const yearVal = yearOfStudy.trim() ? Number(yearOfStudy) : null;
      const semVal = semesterNumber.trim() ? Number(semesterNumber) : null;
      await register({
        full_name: fullName,
        email,
        password,
        student_roll_no: rollNo || undefined,
        program_id: programId || null,
        admission_batch_year: batchVal && !Number.isNaN(batchVal) ? batchVal : null,
        current_academic_year_id: academicYearId || null,
        current_year_of_study: yearVal && !Number.isNaN(yearVal) ? yearVal : null,
        current_semester_number: semVal && !Number.isNaN(semVal) ? semVal : null,
      });
      navigate("/");
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Registration failed");
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="min-h-screen flex items-center justify-center bg-background p-4">
      <Card className="w-full max-w-lg">
        <CardHeader className="space-y-2">
          <div className="flex items-center gap-2.5">
            <div className="h-9 w-9 rounded-md bg-primary text-primary-foreground flex items-center justify-center">
              <GraduationCap className="h-5 w-5" />
            </div>
            <div>
              <CardTitle>Create Student Account</CardTitle>
              <CardDescription>
                {options?.university.name
                  ? `Register under ${options.university.name} to personalize course discovery`
                  : "Access your university's shared knowledge bases"}
              </CardDescription>
            </div>
          </div>
        </CardHeader>
        <CardContent>
          <form onSubmit={handleSubmit} className="space-y-4">
            {error && <Alert variant="destructive">{error}</Alert>}

            {options && (
              <div className="rounded-md border border-border bg-muted/40 px-3 py-2 text-xs text-muted-foreground">
                University: <span className="font-medium text-foreground">{options.university.name}</span>
              </div>
            )}

            <div className="grid gap-4 sm:grid-cols-2">
              <div className="space-y-1.5 sm:col-span-2">
                <Label htmlFor="fullName">Full Name</Label>
                <Input
                  id="fullName"
                  required
                  placeholder="Aarav Verma"
                  value={fullName}
                  onChange={(e) => setFullName(e.target.value)}
                />
              </div>
              <div className="space-y-1.5">
                <Label htmlFor="email">University Email</Label>
                <Input
                  id="email"
                  type="email"
                  required
                  placeholder="aarav@bennett.edu.in"
                  value={email}
                  onChange={(e) => setEmail(e.target.value)}
                />
              </div>
              <div className="space-y-1.5">
                <Label htmlFor="rollNo">Roll Number (Optional)</Label>
                <Input
                  id="rollNo"
                  placeholder="E22CSEU0001"
                  value={rollNo}
                  onChange={(e) => setRollNo(e.target.value)}
                />
              </div>

              {options && options.programs.length > 0 && (
                <div className="space-y-1.5">
                  <Label htmlFor="programId">Academic Program</Label>
                  <Select
                    id="programId"
                    value={programId}
                    onChange={(e) => setProgramId(e.target.value)}
                  >
                    <option value="">Select later</option>
                    {options.programs.map((p) => (
                      <option key={p.id} value={p.id}>
                        {p.code} — {p.name}
                      </option>
                    ))}
                  </Select>
                </div>
              )}

              {options && options.academic_years.length > 0 && (
                <div className="space-y-1.5">
                  <Label htmlFor="academicYearId">Current Academic Year</Label>
                  <Select
                    id="academicYearId"
                    value={academicYearId}
                    onChange={(e) => setAcademicYearId(e.target.value)}
                  >
                    <option value="">Default current session</option>
                    {options.academic_years.map((y) => (
                      <option key={y.id} value={y.id}>
                        {y.label} {y.is_current ? "(Current)" : ""}
                      </option>
                    ))}
                  </Select>
                </div>
              )}

              <div className="space-y-1.5">
                <Label htmlFor="admissionBatch">Admission Batch (Cohort)</Label>
                <Input
                  id="admissionBatch"
                  type="number"
                  min={1990}
                  max={2100}
                  placeholder="2024"
                  value={admissionBatch}
                  onChange={(e) => setAdmissionBatch(e.target.value)}
                />
              </div>

              <div className="space-y-1.5">
                <Label htmlFor="semesterNumber">Current Semester (Optional override)</Label>
                <Input
                  id="semesterNumber"
                  type="number"
                  min={1}
                  max={16}
                  placeholder="Auto from batch or enter 1–16"
                  value={semesterNumber}
                  onChange={(e) => setSemesterNumber(e.target.value)}
                />
              </div>

              <div className="space-y-1.5">
                <Label htmlFor="yearOfStudy">Study Year (Optional override)</Label>
                <Input
                  id="yearOfStudy"
                  type="number"
                  min={1}
                  max={10}
                  placeholder="e.g. 3 (Third Year)"
                  value={yearOfStudy}
                  onChange={(e) => setYearOfStudy(e.target.value)}
                />
              </div>

              <div className="space-y-1.5">
                <Label htmlFor="password">Password (min 8 chars)</Label>
                <Input
                  id="password"
                  type="password"
                  minLength={8}
                  required
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                />
              </div>
            </div>

            <Button type="submit" className="w-full" disabled={submitting}>
              {submitting ? "Creating account..." : "Create Account"}
            </Button>
          </form>
          <p className="mt-4 text-xs text-center text-muted-foreground">
            Already registered?{" "}
            <Link to="/login" className="text-primary font-medium hover:underline">
              Sign in
            </Link>
          </p>
        </CardContent>
      </Card>
    </div>
  );
}
