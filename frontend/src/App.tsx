import React from "react";
import { BrowserRouter, Navigate, Route, Routes } from "react-router-dom";
import { AuthProvider, useAuth } from "@/app/auth-context";
import { AppShell } from "@/components/layout/AppShell";
import { AcademicStructurePage } from "@/pages/AcademicStructurePage";
import { CourseDetailPage } from "@/pages/CourseDetailPage";
import { CoursesPage } from "@/pages/CoursesPage";
import { DashboardPage } from "@/pages/DashboardPage";
import { DocumentLibraryPage } from "@/pages/DocumentLibraryPage";
import { HierarchyPage } from "@/pages/HierarchyPage";
import { IngestionStatusPage } from "@/pages/IngestionStatusPage";
import { LoginPage } from "@/pages/LoginPage";
import { PhasePlaceholderPage } from "@/pages/PhasePlaceholderPage";
import { RegisterPage } from "@/pages/RegisterPage";
import { SettingsPage } from "@/pages/SettingsPage";
import { StudentsPage } from "@/pages/StudentsPage";
import { UploadDocumentsPage } from "@/pages/UploadDocumentsPage";

function ProtectedRoute({ children }: { children: React.ReactNode }) {
  const { user, loading } = useAuth();
  if (loading) {
    return (
      <div className="min-h-screen flex items-center justify-center text-sm text-muted-foreground">
        Loading StudyOS...
      </div>
    );
  }
  if (!user) return <Navigate to="/login" replace />;
  return <>{children}</>;
}

function AdminRoute({ children }: { children: React.ReactNode }) {
  const { hasAnyRole } = useAuth();
  if (!hasAnyRole("super_admin", "admin")) return <Navigate to="/" replace />;
  return <>{children}</>;
}

export function AppRoutes() {
  return (
    <Routes>
      <Route path="/login" element={<LoginPage />} />
      <Route path="/register" element={<RegisterPage />} />

      <Route
        element={
          <ProtectedRoute>
            <AppShell />
          </ProtectedRoute>
        }
      >
        <Route path="/" element={<DashboardPage />} />
        <Route path="/structure" element={<AcademicStructurePage />} />
        <Route path="/courses" element={<CoursesPage />} />
        <Route path="/courses/:courseId" element={<CourseDetailPage />} />
        <Route path="/hierarchy" element={<HierarchyPage />} />
        <Route path="/documents" element={<DocumentLibraryPage />} />
        <Route path="/upload" element={<UploadDocumentsPage />} />
        <Route path="/ingestion" element={<IngestionStatusPage />} />
        <Route
          path="/contributors"
          element={
            <PhasePlaceholderPage
              title="Course Contributors"
              phase="Phase 5"
              description="Manage course-level contributor uploaders, editors, maintainers, and verification approvals."
            />
          }
        />
        <Route
          path="/students"
          element={
            <AdminRoute>
              <StudentsPage />
            </AdminRoute>
          }
        />
        <Route
          path="/mcp"
          element={
            <PhasePlaceholderPage
              title="MCP Configuration"
              phase="Phase 4"
              description="Manage Personal Access Tokens and connect ChatGPT, Claude, Gemini, and IDE clients to StudyOS Remote MCP."
            />
          }
        />
        <Route
          path="/settings"
          element={
            <AdminRoute>
              <SettingsPage />
            </AdminRoute>
          }
        />
      </Route>
      <Route path="*" element={<Navigate to="/" replace />} />
    </Routes>
  );
}

export function App() {
  return (
    <BrowserRouter>
      <AuthProvider>
        <AppRoutes />
      </AuthProvider>
    </BrowserRouter>
  );
}
