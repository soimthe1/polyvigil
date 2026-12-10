import { useEffect, useState } from "react";
import { BrowserRouter, Navigate, Route, Routes, useLocation, useParams } from "react-router-dom";

import { api } from "./api/client";
import { AiPanel } from "./components/AiPanel";
import { AiStatusBanner } from "./components/AiStatusBanner";
import { AlertBanner } from "./components/AlertBanner";
import { Sidebar } from "./components/Sidebar";
import { TopBar } from "./components/TopBar";
import { loadBrand } from "./brand";
import { I18nProvider } from "./i18n/I18nContext";
import { Fleet } from "./pages/Fleet";
import { Login } from "./pages/Login";
import { NodeDetail } from "./pages/NodeDetail";
import { FleetProvider } from "./components/estate/FleetContext";
import { Estate } from "./pages/Estate";
import { TypeDashboard } from "./pages/TypeDashboard";
import { DataFlow } from "./pages/system/DataFlow";
import { SystemAi } from "./pages/system/SystemAi";
import { SystemHealth } from "./pages/system/SystemHealth";
import { Users } from "./pages/system/Users";
import { AuditLog } from "./pages/system/AuditLog";
import { Report } from "./pages/Report";
import { Findings } from "./pages/Findings";
import { QueryHub } from "./pages/QueryHub";
import { SqlServerWorkspace } from "./pages/SqlServerWorkspace";
import { Settings } from "./pages/Settings";
import { ThemeProvider } from "./theme/ThemeContext";

function AppShell() {
  return (
    <FleetProvider>
    <div className="flex h-full">
      <Sidebar />
      <div className="flex min-w-0 flex-1 flex-col overflow-hidden">
        <TopBar />
        <AiStatusBanner />
        <AlertBanner />
        <main className="scroll-thin flex-1 overflow-y-auto p-6">
          <Routes>
            <Route path="/" element={<Estate />} />
            <Route path="/databases" element={<Fleet />} />
            <Route path="/databases/sqlserver/*" element={<SqlServerWorkspace />} />
            <Route path="/databases/:id" element={<NodeDetail />} />
            <Route path="/types/:family" element={<TypeDashboard />} />
            <Route path="/types/:family/:kind" element={<TypeDashboard />} />
            <Route path="/findings" element={<Findings />} />
            <Route path="/queries" element={<QueryHub />} />
            <Route path="/report" element={<Report />} />
            {/* Earlier addresses keep working. */}
            <Route path="/fleet" element={<Navigate to="/databases" replace />} />
            <Route path="/fleet/:id" element={<LegacyNode />} />
            <Route path="/pain-points" element={<LegacyFindings />} />
            {/* Ask AI is now the persistent right-side AiPanel (mounted
                below, on every page) instead of a dedicated route - redirect
                anyone with the old /ask URL bookmarked straight to Overview,
                where the panel is already waiting. */}
            <Route path="/ask" element={<Navigate to="/" replace />} />
            <Route path="/settings" element={<Settings />} />
            <Route path="/system/health" element={<SystemHealth />} />
            <Route path="/system/ai" element={<SystemAi />} />
            <Route path="/system/users" element={<Users />} />
            <Route path="/system/audit" element={<AuditLog />} />
            <Route path="/system/flow" element={<DataFlow />} />
          </Routes>
        </main>
      </div>
      <AiPanel />
    </div>
    </FleetProvider>
  );
}

function LegacyNode() {
  const { id } = useParams();
  return <Navigate to={`/databases/${id}`} replace />;
}

function LegacyFindings() {
  const { search } = useLocation();
  return <Navigate to={`/databases/sqlserver/findings${search}`} replace />;
}

type AuthState = "checking" | "in" | "out";

export default function App() {
  const [defaultLang, setDefaultLang] = useState<"en" | "ar">("en");
  const [brandReady, setBrandReady] = useState(false);
  const [auth, setAuth] = useState<AuthState>("checking");

  useEffect(() => {
    loadBrand().finally(() => setBrandReady(true));
    api
      .authStatus()
      .then((s) => setAuth(!s.enabled || s.user ? "in" : "out"))
      .catch(() => setAuth("in"));
    const onSignInRequired = () => setAuth("out");
    window.addEventListener("polyvigil-signin-required", onSignInRequired);
    return () => window.removeEventListener("polyvigil-signin-required", onSignInRequired);
  }, []);

  useEffect(() => {
    if (auth !== "in") return;
    api
      .getMeta()
      .then((meta) => setDefaultLang(meta.default_language))
      .catch(() => {});
  }, [auth]);

  if (!brandReady || auth === "checking") return null;

  return (
    <ThemeProvider>
      <I18nProvider defaultLang={defaultLang}>
        {auth === "out" ? (
          <Login onSignedIn={() => setAuth("in")} />
        ) : (
          <BrowserRouter>
            <AppShell />
          </BrowserRouter>
        )}
      </I18nProvider>
    </ThemeProvider>
  );
}
