import { useEffect, useState } from "react";
import { ArrowLeft, Trash2 } from "lucide-react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { api, ApiError } from "@/api/client";
import { useAuth } from "@/app/auth-context";
import { CourseHierarchyEditor } from "@/components/academic/CourseHierarchyEditor";
import { Alert } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import type { CourseDetail } from "@/types/api";

export function CourseDetailPage() {
  const { courseId } = useParams<{ courseId: string }>();
  const navigate = useNavigate();
  const { hasAnyRole } = useAuth();
  const isAdmin = hasAnyRole("super_admin", "admin");
  const canManage = hasAnyRole("super_admin", "admin", "contributor");

  const [course, setCourse] = useState<CourseDetail | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);

  const loadCourse = async () => {
    if (!courseId) return;
    try {
      const data = await api.getCourseDetail(courseId);
      setCourse(data);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to load course details");
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    loadCourse();
  }, [courseId]);

  const handleTogglePublish = async () => {
    if (!course) return;
    try {
      await api.updateCourse(course.id, { is_published: !course.is_published });
      await loadCourse();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to update course status");
    }
  };

  const handleDeleteCourse = async () => {
    if (!course) return;
    try {
      await api.deleteCourse(course.id);
      navigate("/courses");
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to delete course");
    }
  };

  if (loading) return <p className="text-sm text-muted-foreground">Loading course...</p>;
  if (error && !course) return <Alert variant="destructive">{error}</Alert>;
  if (!course) return null;

  return (
    <div className="space-y-6">
      <div className="flex flex-col gap-3 sm:flex-row sm:items-start sm:justify-between">
        <div className="space-y-1">
          <Link
            to="/courses"
            className="inline-flex items-center gap-1 text-xs text-muted-foreground hover:text-foreground"
          >
            <ArrowLeft className="h-3.5 w-3.5" /> Back to Courses
          </Link>
          <div className="flex items-center gap-2.5 flex-wrap">
            <Badge variant="secondary">{course.code}</Badge>
            <h1 className="text-2xl font-semibold tracking-tight">{course.title}</h1>
            <Badge variant={course.is_published ? "success" : "warning"}>
              {course.is_published ? "Published" : "Draft"}
            </Badge>
          </div>
          <p className="text-sm text-muted-foreground">
            {[course.program_name, course.semester_label, course.access_policy]
              .filter(Boolean)
              .join(" · ")}
          </p>
        </div>

        {isAdmin && (
          <div className="flex items-center gap-2">
            <Link
              to={`/upload?courseId=${course.id}`}
              className="inline-flex items-center rounded-md bg-primary px-3 py-1.5 text-xs font-medium text-primary-foreground hover:bg-primary/90"
            >
              Upload Material
            </Link>
            <Button variant="outline" size="sm" onClick={handleTogglePublish}>
              {course.is_published ? "Unpublish" : "Publish Course"}
            </Button>
            <Button variant="destructive" size="sm" onClick={handleDeleteCourse}>
              <Trash2 className="h-3.5 w-3.5" /> Delete
            </Button>
          </div>
        )}
      </div>

      {error && <Alert variant="destructive">{error}</Alert>}

      {course.description && (
        <Card>
          <CardHeader>
            <CardTitle>Course Description</CardTitle>
            <CardDescription>
              {course.unit_count} units · {course.topic_count} topics · {course.document_count}{" "}
              documents
            </CardDescription>
          </CardHeader>
          <CardContent className="text-sm text-muted-foreground">{course.description}</CardContent>
        </Card>
      )}

      <CourseHierarchyEditor course={course} canManage={canManage} onRefresh={loadCourse} />
    </div>
  );
}
