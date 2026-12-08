import React, { createContext, useContext, useEffect, useState } from "react";
import { api, clearTokens, getStoredTokens, storeTokens } from "@/api/client";
import type { User } from "@/types/api";

interface AuthContextValue {
  user: User | null;
  loading: boolean;
  login: (email: string, password: string) => Promise<void>;
  register: (payload: {
    email: string;
    password: string;
    full_name: string;
    student_roll_no?: string;
    program_id?: string | null;
    admission_batch_year?: number | null;
    current_academic_year_id?: string | null;
    current_year_of_study?: number | null;
    current_semester_number?: number | null;
  }) => Promise<void>;
  refreshUser: () => Promise<void>;
  logout: () => Promise<void>;
  hasAnyRole: (...roles: string[]) => boolean;
}

const AuthContext = createContext<AuthContextValue | null>(null);

export function AuthProvider({ children }: { children: React.ReactNode }) {
  const [user, setUser] = useState<User | null>(null);
  const [loading, setLoading] = useState(true);

  const refreshUser = async () => {
    const u = await api.me();
    setUser(u);
  };

  useEffect(() => {
    const { accessToken, refreshToken } = getStoredTokens();
    if (!accessToken && !refreshToken) {
      setLoading(false);
      return;
    }
    api
      .me()
      .then((u) => setUser(u))
      .catch(() => {
        clearTokens();
        setUser(null);
      })
      .finally(() => setLoading(false));
  }, []);

  const login = async (email: string, password: string) => {
    const res = await api.login(email, password);
    storeTokens(res.access_token, res.refresh_token);
    setUser(res.user);
  };

  const register = async (payload: {
    email: string;
    password: string;
    full_name: string;
    student_roll_no?: string;
    program_id?: string | null;
    admission_batch_year?: number | null;
    current_academic_year_id?: string | null;
    current_year_of_study?: number | null;
    current_semester_number?: number | null;
  }) => {
    const res = await api.register(payload);
    storeTokens(res.access_token, res.refresh_token);
    setUser(res.user);
  };

  const logout = async () => {
    const { refreshToken } = getStoredTokens();
    try {
      await api.logout(refreshToken);
    } catch {
      // ignore logout error if token already expired
    }
    clearTokens();
    setUser(null);
  };

  const hasAnyRole = (...roles: string[]) =>
    Boolean(user && user.roles.some((r) => roles.includes(r)));

  return (
    <AuthContext.Provider
      value={{ user, loading, login, register, refreshUser, logout, hasAnyRole }}
    >
      {children}
    </AuthContext.Provider>
  );
}

export function useAuth() {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error("useAuth must be used inside AuthProvider");
  return ctx;
}
