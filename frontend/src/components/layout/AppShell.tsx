import {
  Activity,
  BookOpen,
  Building2,
  FileText,
  FolderTree,
  GraduationCap,
  LayoutDashboard,
  LogOut,
  PlugZap,
  Settings,
  Upload,
  UserCheck,
  Users,
} from "lucide-react";
import { NavLink, Outlet } from "react-router-dom";
import { useAuth } from "@/app/auth-context";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";

const NAV_ITEMS = [
  { to: "/", label: "Dashboard", icon: LayoutDashboard, exact: true },
  { to: "/structure", label: "Academic Structure", icon: Building2 },
  { to: "/courses", label: "Courses", icon: BookOpen },
  { to: "/hierarchy", label: "Units & Topics", icon: FolderTree },
  { to: "/documents", label: "Document Library", icon: FileText, phase: "Phase 2" },
  { to: "/upload", label: "Upload Documents", icon: Upload, phase: "Phase 2" },
  { to: "/ingestion", label: "Ingestion Status", icon: Activity, phase: "Phase 2" },
  { to: "/contributors", label: "Course Contributors", icon: UserCheck, phase: "Phase 5" },
  { to: "/students", label: "Student Management", icon: Users, adminOnly: true },
  { to: "/mcp", label: "MCP Configuration", icon: PlugZap, phase: "Phase 4" },
  { to: "/settings", label: "System Settings", icon: Settings, adminOnly: true },
];

export function AppShell() {
  const { user, logout, hasAnyRole } = useAuth();
  const isAdmin = hasAnyRole("super_admin", "admin");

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
          {NAV_ITEMS.filter((item) => !item.adminOnly || isAdmin).map((item) => {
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
                {item.phase && (
                  <span className="text-[10px] px-1.5 py-0.5 rounded bg-secondary text-secondary-foreground">
                    {item.phase}
                  </span>
                )}
              </NavLink>
            );
          })}
        </nav>

        <div className="p-3 border-t border-border space-y-2">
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
        </div>
      </aside>

      <main className="flex-1 min-w-0 overflow-y-auto">
        <div className="max-w-7xl mx-auto p-6">
          <Outlet />
        </div>
      </main>
    </div>
  );
}
