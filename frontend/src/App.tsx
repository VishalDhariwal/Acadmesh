import React from "react";
import { BrowserRouter, Navigate, Route, Routes, useNavigate } from "react-router-dom";
import { AuthProvider, useAuth } from "@/app/auth-context";
import { KnowledgeSourceProvider } from "@/app/knowledge-source-context";
import { RuntimeProvider, useRuntime } from "@/app/runtime-context";
import { AppShell } from "@/components/layout/AppShell";
import { AcademicStructurePage } from "@/pages/AcademicStructurePage";
import { CourseContributorsPage } from "@/pages/CourseContributorsPage";
import { CourseDetailPage } from "@/pages/CourseDetailPage";
import { CoursesPage } from "@/pages/CoursesPage";
import { DashboardPage } from "@/pages/DashboardPage";
import { DesktopCatalogPage } from "@/pages/desktop/DesktopCatalogPage";
import { DesktopContributorPage } from "@/pages/desktop/DesktopContributorPage";
import { DesktopMCPPage } from "@/pages/desktop/DesktopMCPPage";
import { DesktopMyCoursesPage } from "@/pages/desktop/DesktopMyCoursesPage";
import { DesktopOnboardingWizard } from "@/pages/desktop/DesktopOnboardingWizard";
import { DocumentLibraryPage } from "@/pages/DocumentLibraryPage";
import { HierarchyPage } from "@/pages/HierarchyPage";
import { IngestionStatusPage } from "@/pages/IngestionStatusPage";
import { LoginPage } from "@/pages/LoginPage";
import { MCPConfigPage } from "@/pages/MCPConfigPage";
import { ProfilePage } from "@/pages/ProfilePage";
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

function DesktopHomeRoute() {
  const { localProfile, profileLoading } = useRuntime();
  const navigate = useNavigate();
  if (profileLoading) {
    return (
      <div className="min-h-screen flex items-center justify-center text-sm text-muted-foreground">
        Starting StudyOS Desktop...
      </div>
    );
  }
  if (!localProfile?.onboarding_completed) {
    return <DesktopOnboardingWizard onComplete={() => navigate("/")} />;
  }
  return <DesktopCatalogPage onEditProfile={() => navigate("/onboarding")} />;
}

function DesktopOnboardingRoute() {
  const navigate = useNavigate();
  return <DesktopOnboardingWizard onComplete={() => navigate("/")} />;
}

export function AppRoutes() {
  const { isDesktop } = useRuntime();

  if (isDesktop) {
    return (
      <Routes>
        <Route path="/onboarding" element={<DesktopOnboardingRoute />} />
        <Route element={<AppShell />}>
          <Route path="/" element={<DesktopHomeRoute />} />
          <Route path="/my-courses" element={<DesktopMyCoursesPage />} />
          <Route path="/mcp" element={<DesktopMCPPage />} />
          <Route path="/contributor" element={<DesktopContributorPage />} />
        </Route>
        <Route path="*" element={<Navigate to="/" replace />} />
      </Routes>
    );
  }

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
        <Route path="/contributors" element={<CourseContributorsPage />} />
        <Route path="/profile" element={<ProfilePage />} />
        <Route
          path="/students"
          element={
            <AdminRoute>
              <StudentsPage />
            </AdminRoute>
          }
        />
        <Route path="/mcp" element={<MCPConfigPage />} />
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
      <RuntimeProvider>
        <AuthProvider>
          <KnowledgeSourceProvider>
            <AppRoutes />
          </KnowledgeSourceProvider>
        </AuthProvider>
      </RuntimeProvider>
    </BrowserRouter>
  );
}
