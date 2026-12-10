import React, { createContext, useContext, useEffect, useState } from "react";
import { localApi } from "@/api/client";
import type { LocalHealth, LocalStudentProfile } from "@/types/api";

declare global {
  interface Window {
    __TAURI_INTERNALS__?: {
      invoke?: <T = unknown>(cmd: string, args?: Record<string, unknown>) => Promise<T>;
    };
    __STUDYOS_DESKTOP__?: {
      isDesktop?: boolean;
      sidecarUrl?: string;
      mcpHttpUrl?: string;
      kbDir?: string;
      modelCacheDir?: string;
      sidecarRunning?: boolean;
    };
  }
}

const RUNTIME_STORAGE_KEY = "studyos_runtime_mode";
const CATALOG_URL_KEY = "studyos_desktop_catalog_url";
const DEFAULT_SIDECAR_URL = "http://127.0.0.1:8765";

export function detectDesktopRuntime(): boolean {
  if (typeof window !== "undefined") {
    if (window.__TAURI_INTERNALS__ || window.__STUDYOS_DESKTOP__?.isDesktop) {
      return true;
    }
    try {
      if (localStorage.getItem(RUNTIME_STORAGE_KEY) === "desktop") {
        return true;
      }
    } catch {
      // ignore storage errors
    }
  }
  return import.meta.env.VITE_STUDYOS_RUNTIME === "desktop";
}

interface RuntimeContextValue {
  isDesktop: boolean;
  sidecarUrl: string;
  mcpHttpUrl: string;
  catalogUrl: string;
  setCatalogUrl: (url: string) => void;
  localHealth: LocalHealth | null;
  localProfile: LocalStudentProfile | null;
  profileLoading: boolean;
  refreshDesktopState: () => Promise<void>;
  setLocalProfileState: (profile: LocalStudentProfile) => void;
}

const DEFAULT_CONTEXT: RuntimeContextValue = {
  isDesktop: false,
  sidecarUrl: DEFAULT_SIDECAR_URL,
  mcpHttpUrl: `${DEFAULT_SIDECAR_URL}/mcp`,
  catalogUrl: "",
  setCatalogUrl: () => {},
  localHealth: null,
  localProfile: null,
  profileLoading: false,
  refreshDesktopState: async () => {},
  setLocalProfileState: () => {},
};

const RuntimeContext = createContext<RuntimeContextValue>(DEFAULT_CONTEXT);

export function RuntimeProvider({ children }: { children: React.ReactNode }) {
  const [isDesktop, setIsDesktop] = useState<boolean>(detectDesktopRuntime);
  const [sidecarUrl, setSidecarUrl] = useState<string>(
    () => window.__STUDYOS_DESKTOP__?.sidecarUrl || DEFAULT_SIDECAR_URL,
  );
  const [mcpHttpUrl, setMcpHttpUrl] = useState<string>(
    () => window.__STUDYOS_DESKTOP__?.mcpHttpUrl || `${DEFAULT_SIDECAR_URL}/mcp`,
  );
  const [catalogUrl, setCatalogUrlState] = useState<string>(() => {
    try {
      return localStorage.getItem(CATALOG_URL_KEY) || "";
    } catch {
      return "";
    }
  });
  const [localHealth, setLocalHealth] = useState<LocalHealth | null>(null);
  const [localProfile, setLocalProfile] = useState<LocalStudentProfile | null>(null);
  const [profileLoading, setProfileLoading] = useState<boolean>(detectDesktopRuntime);

  const setCatalogUrl = (url: string) => {
    const clean = url.trim();
    setCatalogUrlState(clean);
    try {
      if (clean) localStorage.setItem(CATALOG_URL_KEY, clean);
      else localStorage.removeItem(CATALOG_URL_KEY);
    } catch {
      // ignore
    }
  };

  const refreshDesktopState = async () => {
    if (!isDesktop) return;
    setProfileLoading(true);
    try {
      const [h, p] = await Promise.all([
        localApi.probeHealth(sidecarUrl).catch(() => null),
        localApi.getProfile(sidecarUrl).catch(() => null),
      ]);
      if (h) setLocalHealth(h);
      if (p) setLocalProfile(p);
    } finally {
      setProfileLoading(false);
    }
  };

  useEffect(() => {
    const handler = (ev: Event) => {
      const detail = (ev as CustomEvent).detail as Window["__STUDYOS_DESKTOP__"];
      if (detail?.isDesktop) {
        setIsDesktop(true);
        if (detail.sidecarUrl) setSidecarUrl(detail.sidecarUrl);
        if (detail.mcpHttpUrl) setMcpHttpUrl(detail.mcpHttpUrl);
      }
    };
    window.addEventListener("studyos:desktop-ready", handler);
    const tauriInvoke = window.__TAURI_INTERNALS__?.invoke;
    if (typeof tauriInvoke === "function") {
      void tauriInvoke<Window["__STUDYOS_DESKTOP__"]>("get_desktop_runtime_info")
        .then((info) => {
          if (info?.isDesktop) {
            setIsDesktop(true);
            if (info.sidecarUrl) setSidecarUrl(info.sidecarUrl);
            if (info.mcpHttpUrl) setMcpHttpUrl(info.mcpHttpUrl);
          }
        })
        .catch(() => {});
    }
    return () => window.removeEventListener("studyos:desktop-ready", handler);
  }, []);

  useEffect(() => {
    if (isDesktop) {
      void refreshDesktopState();
    } else {
      setProfileLoading(false);
    }
  }, [isDesktop, sidecarUrl]);

  return (
    <RuntimeContext.Provider
      value={{
        isDesktop,
        sidecarUrl,
        mcpHttpUrl,
        catalogUrl,
        setCatalogUrl,
        localHealth,
        localProfile,
        profileLoading,
        refreshDesktopState,
        setLocalProfileState: setLocalProfile,
      }}
    >
      {children}
    </RuntimeContext.Provider>
  );
}

export function useRuntime(): RuntimeContextValue {
  return useContext(RuntimeContext);
}
