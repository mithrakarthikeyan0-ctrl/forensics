import { HealthStatus } from './components/HealthStatus'

export function App() {
  return (
    <div className="min-h-screen bg-slate-950 text-slate-100 flex flex-col">
      {/* Top Navigation Bar */}
      <header className="border-b border-slate-800/80 bg-slate-900/50 backdrop-blur px-6 py-4">
        <div className="max-w-6xl mx-auto flex items-center justify-between">
          <div className="flex items-center gap-3">
            <div className="w-8 h-8 rounded-lg bg-indigo-600 flex items-center justify-center font-bold text-white shadow-indigo-500/30 shadow-md">
              P
            </div>
            <div>
              <h1 className="font-bold text-slate-100 text-base leading-tight">
                Provenance-Aware Multimodal Forensic Intelligence
              </h1>
              <p className="text-xs text-slate-400">Phase 1: Initial Scaffolding & Architecture</p>
            </div>
          </div>
          <span className="px-3 py-1 text-xs font-medium rounded-full bg-indigo-500/10 text-indigo-400 border border-indigo-500/20">
            7-Day Prototype
          </span>
        </div>
      </header>

      {/* Main Content Area */}
      <main className="flex-1 max-w-6xl w-full mx-auto p-6 space-y-6">
        {/* Backend Connectivity Status */}
        <HealthStatus />

        {/* Prototype Roadmap & Architecture Summary */}
        <div className="bg-slate-900 border border-slate-800 rounded-xl p-6 shadow-xl">
          <h2 className="text-xl font-semibold text-slate-100 mb-2">Forensic Pipeline Architecture</h2>
          <p className="text-sm text-slate-400 mb-6">
            Modular layers designed for cryptographic provenance tracking, multi-modal evidence ingestion, and auditable verification.
          </p>

          <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
            <div className="p-4 rounded-lg bg-slate-950/70 border border-slate-800">
              <span className="text-xs font-semibold text-emerald-400 uppercase tracking-wider">Day 1 • Completed</span>
              <h3 className="text-base font-semibold text-slate-200 mt-1">Initial Scaffolding</h3>
              <p className="text-xs text-slate-400 mt-2">
                FastAPI, SQLite & SQLAlchemy setup, React + Vite + TypeScript frontend, Tailwind CSS, and .env configuration.
              </p>
            </div>

            <div className="p-4 rounded-lg bg-slate-950/70 border border-slate-800 opacity-80">
              <span className="text-xs font-semibold text-indigo-400 uppercase tracking-wider">Day 2 • Next</span>
              <h3 className="text-base font-semibold text-slate-200 mt-1">Evidence Ingestion & SHA-256</h3>
              <p className="text-xs text-slate-400 mt-2">
                Multipart evidence upload, cryptographic SHA-256 hashing, metadata extraction, and immutable provenance records.
              </p>
            </div>

            <div className="p-4 rounded-lg bg-slate-950/70 border border-slate-800 opacity-60">
              <span className="text-xs font-semibold text-slate-400 uppercase tracking-wider">Days 3 - 7</span>
              <h3 className="text-base font-semibold text-slate-200 mt-1">Intelligence & Graph</h3>
              <p className="text-xs text-slate-400 mt-2">
                Multimodal embeddings, cross-modal contradiction detection, timeline reconstruction, and evidence graph visualization.
              </p>
            </div>
          </div>
        </div>
      </main>

      {/* Footer */}
      <footer className="border-t border-slate-800/80 px-6 py-4 text-center text-xs text-slate-500">
        Provenance-Aware Multimodal Forensic Intelligence Framework &bull; Designed for auditability & integrity
      </footer>
    </div>
  )
}

export default App
