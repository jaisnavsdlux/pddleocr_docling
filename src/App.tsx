import React, { useState, useEffect } from "react";
import { BoomerangLogo } from "./Logo";
import { Workspace } from "./Workspace";
import { BookOpen, LogOut } from "lucide-react";
import { setApiUserId } from "./api";

export interface UserSession {
  id: string;
  email: string;
  role: string;
}

export default function App() {
  // Session persistence in localStorage
  const [user, setUser] = useState<UserSession | null>(() => {
    const saved = localStorage.getItem("strelza_session");
    if (saved) {
      try {
        const u = JSON.parse(saved);
        setApiUserId(u.id);   // restore header for API calls
        return u;
      } catch { return null; }
    }
    return null;
  });

  const [showInstructions, setShowInstructions] = useState(false);
  const [authEmail, setAuthEmail] = useState("");
  const [authPassword, setAuthPassword] = useState("");
  const [authError, setAuthError] = useState("");

  const handleLogin = async (e: React.FormEvent) => {
    e.preventDefault();
    setAuthError("");
    try {
      const resp = await fetch("http://localhost:5000/api/auth/login", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ email: authEmail, password: authPassword }),
      });
      if (!resp.ok) {
        const data = await resp.json();
        throw new Error(data.error || "Authentication failed");
      }
      const userData: UserSession = await resp.json();
      setUser(userData);
      setApiUserId(userData.id);
      localStorage.setItem("strelza_session", JSON.stringify(userData));
    } catch (err: any) {
      setAuthError(err.message);
    }
  };

  const handleLogout = () => {
    setUser(null);
    setApiUserId("");
    localStorage.removeItem("strelza_session");
  };

  // If not logged in, show dedicated standalone Login / Account Page
  if (!user) {
    return (
      <div className="min-h-screen bg-slate-950 flex flex-col justify-center items-center p-6 text-white">
        <div className="w-full max-w-md bg-slate-900 border border-slate-800 rounded-3xl p-8 shadow-2xl space-y-6">
          <div className="text-center space-y-2">
            <div className="inline-flex p-3 bg-purple-500/10 border border-purple-500/20 rounded-2xl mb-2">
              <BoomerangLogo className="w-10 h-10" />
            </div>
            <h1 className="text-2xl font-serif tracking-tight text-white">Strelza Platform</h1>
            <p className="text-xs text-slate-400">Sign in to access your assigned engineering validation projects</p>
          </div>

          {authError && (
            <div className="p-3 bg-red-500/10 border border-red-500/20 text-red-400 text-xs rounded-xl">
              {authError}
            </div>
          )}

          <form onSubmit={handleLogin} className="space-y-4">
            <div>
              <label className="block text-xs font-medium text-slate-300 mb-1">Email Address</label>
              <input
                type="email"
                required
                value={authEmail}
                onChange={(e) => setAuthEmail(e.target.value)}
                placeholder="e.g. admin@gmail.com"
                className="w-full bg-slate-950 border border-slate-800 rounded-xl px-4 py-3 text-sm text-white placeholder-slate-600 outline-none focus:border-purple-500 transition-colors"
              />
            </div>

            <div>
              <label className="block text-xs font-medium text-slate-300 mb-1">Password</label>
              <input
                type="password"
                required
                value={authPassword}
                onChange={(e) => setAuthPassword(e.target.value)}
                placeholder="••••••••"
                className="w-full bg-slate-950 border border-slate-800 rounded-xl px-4 py-3 text-sm text-white placeholder-slate-600 outline-none focus:border-purple-500 transition-colors"
              />
            </div>

            <button
              type="submit"
              className="w-full py-3 bg-purple-600 hover:bg-purple-500 text-white font-medium text-sm rounded-xl transition-colors shadow-lg shadow-purple-600/20"
            >
              Sign In / Create Account
            </button>
          </form>

          <div className="pt-4 border-t border-slate-800 text-[11px] text-slate-500 space-y-1">
            <p className="font-semibold text-slate-400">Default Test Accounts:</p>
            <p>• Super Admin: <code className="text-slate-300">admin@gmail.com</code> / <code className="text-slate-300">admin@1234</code></p>
            <p>• Engineers: <code className="text-slate-300">engineer01@gmail.com</code>, <code className="text-slate-300">engineer02@gmail.com</code>, <code className="text-slate-300">user01@gmail.com</code></p>
          </div>
        </div>
      </div>
    );
  }

  return (
    <div className="min-h-screen bg-white overflow-x-hidden">
      {/* Platform Header */}
      <header className="fixed top-0 left-0 right-0 z-50 px-6 sm:px-10 py-4 bg-white/95 backdrop-blur-md border-b border-gray-200">
        <div className="flex items-center justify-between">
          <div className="flex items-center gap-3">
            <BoomerangLogo className="w-8 h-8" />
            <span className="font-semibold text-base tracking-tight text-[#191919]">
              Strelza Engineering Platform
            </span>
          </div>

          <div className="flex items-center gap-4">
            <button
              onClick={() => setShowInstructions(!showInstructions)}
              className="flex items-center gap-2 px-3.5 py-2 bg-gray-100 hover:bg-gray-200 text-[#191919] text-xs font-semibold rounded-lg transition-colors"
            >
              <BookOpen className="w-4 h-4" />
              {showInstructions ? "Hide Guide" : "Guide & Help"}
            </button>

            <div className="flex items-center gap-2 border-l border-gray-200 pl-4">
              <div className="text-right">
                <p className="text-xs font-semibold text-[#191919]">{user.email}</p>
                <span className="text-[10px] font-bold text-purple-700 bg-purple-50 px-2 py-0.5 rounded border border-purple-200">
                  {user.role}
                </span>
              </div>
              <button
                onClick={handleLogout}
                title="Sign Out"
                className="p-2 text-gray-500 hover:text-red-600 hover:bg-red-50 rounded-lg transition-colors"
              >
                <LogOut className="w-4 h-4" />
              </button>
            </div>
          </div>
        </div>
      </header>

      {/* Guide Drawer */}
      {showInstructions && (
        <div className="pt-20 px-6 max-w-7xl mx-auto">
          <div className="p-6 bg-slate-900 text-white rounded-2xl border border-slate-800 shadow-xl space-y-4 text-xs leading-relaxed">
            <h2 className="text-base font-semibold text-purple-400">System Workflow & How-To Guide</h2>
            <div className="grid md:grid-cols-3 gap-6 text-slate-300">
              <div className="space-y-2">
                <p className="font-bold text-white uppercase tracking-wider text-[10px]">1. Role Matrix & Access</p>
                <p>• <strong>Super Admin</strong>: Create/delete projects, manage user roles, and view append-only Audit Trails & Telemetry Logs.</p>
                <p>• <strong>Engineers</strong>: Access explicitly assigned projects. Unassigned accounts see zero projects.</p>
              </div>

              <div className="space-y-2">
                <p className="font-bold text-white uppercase tracking-wider text-[10px]">2. Assign & Revoke Access</p>
                <p>• Super Admin allocates projects in the <code>User Roles</code> tab using <code>+ Assign Project</code>.</p>
                <p>• Click the <code>×</code> badge on assigned projects to immediately revoke access.</p>
              </div>

              <div className="space-y-2">
                <p className="font-bold text-white uppercase tracking-wider text-[10px]">3. Execution & Telemetry</p>
                <p>• Upload drawings and reference documents (PDFs & DOCXs).</p>
                <p>• Execute evaluations using <code>gemma4:cloud</code> with our RAG engine.</p>
              </div>
            </div>
          </div>
        </div>
      )}

      {/* Main Workspace for Logged-In User */}
      <Workspace user={user} />
    </div>
  );
}
