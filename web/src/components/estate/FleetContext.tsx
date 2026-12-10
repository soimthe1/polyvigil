import { createContext, useCallback, useContext, useEffect, useMemo, useState } from "react";

import { api } from "../../api/client";
import type { FleetNode, KindSpec, KindsResponse } from "../../api/types";

// One live copy of the fleet and the type registry for the whole shell (sidebar, pages), so they
// agree with each other and the API is polled once.
const POLL_MS = 20000;

interface FleetState {
  nodes: FleetNode[] | null;
  kinds: KindsResponse | null;
  specs: Record<string, KindSpec>;
  role: "viewer" | "operator" | "admin" | null;
  reload: () => void;
}

const Ctx = createContext<FleetState>({ nodes: null, kinds: null, specs: {}, role: null, reload: () => {} });

export function FleetProvider({ children }: { children: React.ReactNode }) {
  const [nodes, setNodes] = useState<FleetNode[] | null>(null);
  const [kinds, setKinds] = useState<KindsResponse | null>(null);
  const [role, setRole] = useState<FleetState["role"]>(null);
  const reload = useCallback(() => {
    api.getFleet().then((f) => setNodes(f.nodes), () => {});
  }, []);
  useEffect(() => {
    api.getKinds().then(setKinds, () => {});
    api.authStatus().then((s) => setRole(s.role ?? null), () => {});
    reload();
    const id = window.setInterval(reload, POLL_MS);
    return () => window.clearInterval(id);
  }, [reload]);
  const specs = useMemo(() => Object.fromEntries((kinds?.kinds ?? []).map((k) => [k.kind, k])), [kinds]);
  return <Ctx.Provider value={{ nodes, kinds, specs, role, reload }}>{children}</Ctx.Provider>;
}

export const useFleet = () => useContext(Ctx);
