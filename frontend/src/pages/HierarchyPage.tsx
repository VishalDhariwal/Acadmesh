import { useEffect, useState } from "react";
import { api, ApiError } from "@/api/client";
import { useAuth } from "@/app/auth-context";
import { CourseHierarchyEditor } from "@/components/academic/CourseHierarchyEditor";
import { Alert } from "@/components/ui/alert";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Label, Select } from "@/components/ui/input";
import type { Course, CourseDetail } from "@/types/api";

export function HierarchyPage() {
  const { hasAnyRole } = useAuth();
  const canManage = hasAnyRole("super_admin", "admin", "contributor");

  const [courses, setCourses] = useState<Course[]>([]);
  const [selectedId, setSelectedId] = useState("");
  const [detail, setDetail] = useState<CourseDetail | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    api
      .listCourses()
      .then((list) => {
        setCourses(list);
        if (list[0]) setSelectedId(list[0].id);
      })
      .catch((err) => setError(err instanceof ApiError ? err.message : "Failed to load courses"));
  }, []);

  const loadDetail = async (id = selectedId) => {
    if (!id) return;
    try {
      const d = await api.getCourseDetail(id);
      setDetail(d);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to load hierarchy");
    }
  };

  useEffect(() => {
    loadDetail(selectedId);
  }, [selectedId]);

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-2xl font-semibold tracking-tight">Units & Topics Manager</h1>
        <p className="text-sm text-muted-foreground">
          Manage Unit → Topic → Prerequisite → Subtopic hierarchies across courses.
        </p>
      </div>

      {error && <Alert variant="destructive">{error}</Alert>}

      <Card>
        <CardHeader>
          <CardTitle>Select Course</CardTitle>
        </CardHeader>
        <CardContent>
          <div className="max-w-md space-y-1.5">
            <Label>Active Course</Label>
            <Select value={selectedId} onChange={(e) => setSelectedId(e.target.value)}>
              <option value="">Choose a course...</option>
              {courses.map((c) => (
                <option key={c.id} value={c.id}>
                  {c.code} — {c.title}
                </option>
              ))}
            </Select>
          </div>
        </CardContent>
      </Card>

      {detail && (
        <CourseHierarchyEditor
          course={detail}
          canManage={canManage}
          onRefresh={() => loadDetail(detail.id)}
        />
      )}
    </div>
  );
}
