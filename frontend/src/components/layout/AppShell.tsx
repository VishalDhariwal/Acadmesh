import {
  Activity,
  BookOpen,
  Building2,
  Database,
  FileText,
  FolderTree,
  GraduationCap,
  HardDrive,
  Layers,
  LayoutDashboard,
  LogOut,
  PackageCheck,
  PlugZap,
  RefreshCw,
  Settings,
  Upload,
  UserCheck,
  UserCog,
  Users,
} from "lucide-react";
import { NavLink, Outlet } from "react-router-dom";
import { useAuth } from "@/app/auth-context";
import { useKnowledgeSource } from "@/app/knowledge-source-context";
import { useRuntime } from "@/app/runtime-context";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { cn } from "@/lib/utils";
import type { KnowledgeSource } from "@/types/api";

const SOURCE_OPTIONS: Array<{ value: KnowledgeSource; label: string; icon: typeof Database }> = [
  { value: "shared", label: "Shared University Library", icon: Database },
  { value: "local", label: "My Local Knowledge", icon: HardDrive },
  { value: "both", label: "Both Sources", icon: Layers },
];

const NAV_ITEMS = [
  { to: "/", label: "Dashboard", icon: LayoutDashboard, exact: true },
  { to: "/structure", label: "Academic Structure", icon: Building2 },
  { to: "/courses", label: "Courses", icon: BookOpen },
  { to: "/hierarchy", label: "Units & Topics", icon: FolderTree },
  { to: "/documents", label: "Document Library", icon: FileText },
  { to: "/upload", label: "Upload Documents", icon: Upload },
  { to: "/ingestion", label: "Ingestion Status", icon: Activity },
  { to: "/contributors", label: "Course Contributors", icon: UserCheck },
  { to: "/profile", label: "Academic Profile", icon: UserCog },
  { to: "/students", label: "Student Management", icon: Users, adminOnly: true },
  { to: "/mcp", label: "MCP Configuration", icon: PlugZap },
  { to: "/settings", label: "System Settings", icon: Settings, adminOnly: true },
];

const DESKTOP_NAV_ITEMS = [
  { to: "/", label: "Semester Catalog", icon: BookOpen, exact: true },
  { to: "/my-courses", label: "My MCP Courses & Notes", icon: HardDrive, exact: false },
  { to: "/mcp", label: "Local MCP & Inspector", icon: PlugZap, exact: false },
  { to: "/contributor", label: "Contributor Builder", icon: PackageCheck, exact: false },
  { to: "/onboarding", label: "Branch & Semester", icon: UserCog, exact: false },
];

export function AppShell() {
  const { user, logout, hasAnyRole } = useAuth();
  const { isDesktop, localProfile, localHealth } = useRuntime();
  const {
    source,
    setSource,
    localGatewayUrl,
    setLocalGatewayUrl,
    localStatus,
    localError,
    checkLocalConnection,
  } = useKnowledgeSource();
  const isAdmin = hasAnyRole("super_admin", "admin");
  const navItems = isDesktop
    ? DESKTOP_NAV_ITEMS
    : NAV_ITEMS.filter((item) => !item.adminOnly || isAdmin);

  return (
    <div className="min-h-screen flex bg-background text-foreground">
      <aside className="w-64 shrink-0 border-r border-border bg-card flex flex-col">
        <div className="h-14 px-4 border-b border-border flex items-center gap-2.5">
          <div className="h-8 w-8 rounded-md bg-primary text-primary-foreground flex items-center justify-center">
            <GraduationCap className="h-4 w-4" />
          </div>
          <div>
            <p className="text-sm font-semibold tracking-tight">StudyOS</p>
            <p className="text-[11px] text-muted-foreground">Academic Knowledge Layer</p>
          </div>
        </div>

        <nav className="flex-1 p-3 space-y-1 overflow-y-auto">
          {navItems.map((item) => {
            const Icon = item.icon;
            return (
              <NavLink
                key={item.to}
                to={item.to}
                end={item.exact}
                className={({ isActive }) =>
                  cn(
                    "flex items-center justify-between rounded-md px-3 py-2 text-sm transition-colors",
                    isActive
                      ? "bg-primary text-primary-foreground font-medium"
                      : "text-muted-foreground hover:bg-accent hover:text-accent-foreground",
                  )
                }
              >
                <span className="flex items-center gap-2.5">
                  <Icon className="h-4 w-4 shrink-0" />
                  <span>{item.label}</span>
                </span>
              </NavLink>
            );
          })}
        </nav>

        <div className="p-3 border-t border-border space-y-2">
          {isDesktop ? (
            <div className="px-2 space-y-1">
              <p className="text-xs font-medium truncate">
                {localProfile?.branch_code || "Desktop Student"} · Sem{" "}
                {localProfile?.current_semester_number ?? "-"}
              </p>
              <p className="text-[11px] text-muted-foreground truncate">
                {localProfile?.university_name || "Local-First Mode"}
              </p>
              <Badge
                variant={localHealth?.status === "ok" ? "success" : "secondary"}
                className="text-[10px]"
              >
                {localHealth?.status === "ok" ? "Sidecar Running" : "Sidecar Offline"}
              </Badge>
            </div>
          ) : (
            <>
              <div className="px-2">
                <p className="text-xs font-medium truncate">{user?.full_name}</p>
                <p className="text-[11px] text-muted-foreground truncate">{user?.email}</p>
                <div className="flex flex-wrap gap-1 mt-1.5">
                  {user?.roles.map((r) => (
                    <Badge key={r} variant="secondary" className="text-[10px]">
                      {r}
                    </Badge>
                  ))}
                </div>
              </div>
              <Button variant="outline" size="sm" className="w-full justify-start" onClick={logout}>
                <LogOut className="h-3.5 w-3.5" />
                Sign out
              </Button>
            </>
          )}
        </div>
      </aside>

      <main className="flex-1 min-w-0 overflow-y-auto flex flex-col">
        <div className="border-b border-border bg-card/60 px-6 py-2.5">
          <div className="max-w-7xl mx-auto flex flex-col gap-2 lg:flex-row lg:items-center lg:justify-between">
            <div className="flex flex-wrap items-center gap-2">
              <span className="text-xs font-medium text-muted-foreground mr-1">
                Knowledge Source:
              </span>
              <div
                className="inline-flex rounded-md border border-border bg-background p-0.5 gap-0.5"
                role="group"
                aria-label="Knowledge Source Selector"
              >
                {SOURCE_OPTIONS.map((opt) => {
                  const Icon = opt.icon;
                  return (
                    <Button
                      key={opt.value}
                      type="button"
                      size="sm"
                      variant={source === opt.value ? "default" : "ghost"}
                      className="h-7 px-2.5 text-xs"
                      onClick={() => setSource(opt.value)}
                    >
                      <Icon className="h-3.5 w-3.5" />
                      <span>{opt.label}</span>
                    </Button>
                  );
                })}
              </div>
              {source !== "shared" && (
                <Badge
                  variant={
                    localStatus === "connected"
                      ? "success"
                      : localStatus === "unavailable"
                        ? "destructive"
                        : "secondary"
                  }
                  className="text-[11px]"
                >
                  {localStatus === "connected"
                    ? "Local Mode B Connected"
                    : localStatus === "checking"
                      ? "Checking Mode B..."
                      : "Local Mode B Offline"}
                </Badge>
              )}
            </div>

            {source !== "shared" && (
              <div className="flex flex-wrap items-center gap-2">
                <Input
                  aria-label="Local Mode B Runtime URL"
                  className="h-7 w-52 text-xs font-mono"
                  value={localGatewayUrl}
                  onChange={(e) => setLocalGatewayUrl(e.target.value)}
                  placeholder="http://localhost:8765"
                />
                <Button
                  type="button"
                  size="sm"
                  variant="outline"
                  className="h-7 px-2 text-xs"
                  onClick={() => checkLocalConnection()}
                >
                  <RefreshCw className="h-3 w-3" /> Check Local Runtime
                </Button>
              </div>
            )}
          </div>
          {source !== "shared" && localError && (
            <p className="max-w-7xl mx-auto mt-1.5 text-[11px] text-destructive">{localError}</p>
          )}
        </div>

        <div className="max-w-7xl w-full mx-auto p-6">
          <Outlet />
        </div>
      </main>
    </div>
  );
}
