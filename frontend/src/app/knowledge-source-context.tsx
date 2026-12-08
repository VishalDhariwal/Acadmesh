import React, { createContext, useContext, useState } from "react";
import { localApi } from "@/api/client";
import type { KnowledgeSource, LocalHealth } from "@/types/api";

const SOURCE_STORAGE_KEY = "studyos_knowledge_source";
const GATEWAY_STORAGE_KEY = "studyos_local_gateway_url";
const DEFAULT_LOCAL_GATEWAY_URL = "http://localhost:8765";

export type LocalConnectionStatus = "idle" | "checking" | "connected" | "unavailable";

interface KnowledgeSourceContextValue {
  source: KnowledgeSource;
  setSource: (next: KnowledgeSource) => void;
  localGatewayUrl: string;
  setLocalGatewayUrl: (url: string) => void;
  localStatus: LocalConnectionStatus;
  localHealth: LocalHealth | null;
  localError: string | null;
  checkLocalConnection: (overrideUrl?: string) => Promise<boolean>;
}

const FALLBACK_VALUE: KnowledgeSourceContextValue = {
  source: "shared",
  setSource: () => {},
  localGatewayUrl: DEFAULT_LOCAL_GATEWAY_URL,
  setLocalGatewayUrl: () => {},
  localStatus: "idle",
  localHealth: null,
  localError: null,
  checkLocalConnection: async () => false,
};

const KnowledgeSourceContext = createContext<KnowledgeSourceContextValue>(FALLBACK_VALUE);

function readInitialSource(): KnowledgeSource {
  try {
    const raw = localStorage.getItem(SOURCE_STORAGE_KEY);
    if (raw === "shared" || raw === "local" || raw === "both") return raw;
  } catch {
    // ignore storage errors in restricted environments
  }
  return "shared";
}

function readInitialGateway(): string {
  try {
    return localStorage.getItem(GATEWAY_STORAGE_KEY) || DEFAULT_LOCAL_GATEWAY_URL;
  } catch {
    return DEFAULT_LOCAL_GATEWAY_URL;
  }
}

export function KnowledgeSourceProvider({ children }: { children: React.ReactNode }) {
  const [source, setSourceState] = useState<KnowledgeSource>(readInitialSource);
  const [localGatewayUrl, setGatewayState] = useState<string>(readInitialGateway);
  const [localStatus, setLocalStatus] = useState<LocalConnectionStatus>("idle");
  const [localHealth, setLocalHealth] = useState<LocalHealth | null>(null);
  const [localError, setLocalError] = useState<string | null>(null);

  const checkLocalConnection = async (overrideUrl?: string): Promise<boolean> => {
    const targetUrl = (overrideUrl ?? localGatewayUrl).trim() || DEFAULT_LOCAL_GATEWAY_URL;
    setLocalStatus("checking");
    setLocalError(null);
    try {
      const health = await localApi.probeHealth(targetUrl);
      setLocalHealth(health);
      setLocalStatus("connected");
      return true;
    } catch {
      setLocalHealth(null);
      setLocalStatus("unavailable");
      setLocalError(
        `Local Mode B runtime unreachable at ${targetUrl}. Start it with: python -m app.cli local-serve --port 8765`,
      );
      return false;
    }
  };

  const setSource = (next: KnowledgeSource) => {
    setSourceState(next);
    try {
      localStorage.setItem(SOURCE_STORAGE_KEY, next);
    } catch {
      // ignore
    }
    if (next !== "shared") {
      void checkLocalConnection();
    }
  };

  const setLocalGatewayUrl = (url: string) => {
    const clean = url.trim();
    setGatewayState(clean);
    try {
      localStorage.setItem(GATEWAY_STORAGE_KEY, clean);
    } catch {
      // ignore
    }
  };

  return (
    <KnowledgeSourceContext.Provider
      value={{
        source,
        setSource,
        localGatewayUrl,
        setLocalGatewayUrl,
        localStatus,
        localHealth,
        localError,
        checkLocalConnection,
      }}
    >
      {children}
    </KnowledgeSourceContext.Provider>
  );
}

export function useKnowledgeSource(): KnowledgeSourceContextValue {
  return useContext(KnowledgeSourceContext);
}
