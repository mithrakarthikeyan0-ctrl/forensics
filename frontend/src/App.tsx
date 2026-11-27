import { useState } from 'react'
import { CaseDetailView } from './components/CaseDetail'
import { CaseList } from './components/CaseList'
import { HealthStatus } from './components/HealthStatus'

export function App() {
  const [selectedCaseId, setSelectedCaseId] = useState<number | null>(null)
  const [activeTab, setActiveTab] = useState<'cases' | 'system'>('cases')

  return (
    <div className="min-h-screen bg-slate-950 text-slate-100 flex flex-col font-sans">
      {/* Top Header */}
      <header className="border-b border-slate-800/80 bg-slate-900/60 backdrop-blur px-6 py-3.5 sticky top-0 z-40">
        <div className="max-w-7xl mx-auto flex flex-col sm:flex-row sm:items-center justify-between gap-3">
          <div className="flex items-center gap-3">
            <div className="w-9 h-9 rounded-xl bg-indigo-600 flex items-center justify-center font-black text-white shadow-indigo-500/30 shadow-md text-base">
              P
            </div>
            <div>
              <h1 className="font-bold text-slate-100 text-sm sm:text-base leading-tight">
                Provenance-Aware Multimodal Forensic Intelligence
              </h1>
              <p className="text-[11px] text-slate-400">
                Core Module 1: Multimodal Evidence Ingestion & Cryptographic Provenance
              </p>
            </div>
          </div>

          {/* Navigation Controls */}
          <div className="flex items-center gap-2">
            <button
              onClick={() => {
                setSelectedCaseId(null)
                setActiveTab('cases')
              }}
              className={`px-3 py-1.5 rounded-lg text-xs font-semibold transition cursor-pointer ${activeTab === 'cases' && selectedCaseId === null
                  ? 'bg-indigo-600 text-white'
                  : 'bg-slate-800 text-slate-300 hover:bg-slate-700'
                }`}
            >
              Cases Vault
            </button>
            <button
              onClick={() => setActiveTab('system')}
              className={`px-3 py-1.5 rounded-lg text-xs font-semibold transition cursor-pointer ${activeTab === 'system'
                  ? 'bg-indigo-600 text-white'
                  : 'bg-slate-800 text-slate-300 hover:bg-slate-700'
                }`}
            >
              System Diagnostics
            </button>
          </div>
        </div>
      </header>

      {/* Main Container */}
      <main className="flex-1 max-w-7xl w-full mx-auto p-6 space-y-6">
        {activeTab === 'system' ? (
          <div className="space-y-6">
            <HealthStatus />
            <div className="bg-slate-900 border border-slate-800 rounded-xl p-6 shadow-xl">
              <h3 className="text-lg font-semibold text-slate-100 mb-2">Ingestion Engine Architecture</h3>
              <p className="text-xs text-slate-400 mb-4">
                Strict multi-stage pipeline: Signature Validation → Secure Storage → Chunked SHA-256 → Metadata Extraction → Provenance Registration.
              </p>
              <div className="grid grid-cols-1 md:grid-cols-5 gap-3 text-xs">
                <div className="p-3 bg-slate-950 rounded-lg border border-slate-800">
                  <span className="text-indigo-400 font-bold block mb-1">1. Validation</span>
                  <span className="text-slate-400 text-[11px]">Enforces magic byte signatures & 100MB limits.</span>
                </div>
                <div className="p-3 bg-slate-950 rounded-lg border border-slate-800">
                  <span className="text-indigo-400 font-bold block mb-1">2. Storage</span>
                  <span className="text-slate-400 text-[11px]">Safe UUID filenames in isolated case vaults.</span>
                </div>
                <div className="p-3 bg-slate-950 rounded-lg border border-slate-800">
                  <span className="text-indigo-400 font-bold block mb-1">3. Hashing</span>
                  <span className="text-slate-400 text-[11px]">64KB chunk-streamed SHA-256 fingerprinting.</span>
                </div>
                <div className="p-3 bg-slate-950 rounded-lg border border-slate-800">
                  <span className="text-indigo-400 font-bold block mb-1">4. Metadata</span>
                  <span className="text-slate-400 text-[11px]">Deep EXIF, document, and structural extraction.</span>
                </div>
                <div className="p-3 bg-slate-950 rounded-lg border border-slate-800">
                  <span className="text-indigo-400 font-bold block mb-1">5. Provenance</span>
                  <span className="text-slate-400 text-[11px]">Immutable chain-of-custody audit logs in SQLite.</span>
                </div>
              </div>
            </div>
          </div>
        ) : selectedCaseId !== null ? (
          <CaseDetailView
            caseId={selectedCaseId}
            onBack={() => setSelectedCaseId(null)}
          />
        ) : (
          <CaseList onSelectCase={(id) => setSelectedCaseId(id)} />
        )}
      </main>

      {/* Footer */}
      <footer className="border-t border-slate-800/80 px-6 py-4 text-center text-xs text-slate-500">
        Provenance-Aware Multimodal Forensic Intelligence Framework &bull; Designed for strict auditability & cryptographic chain-of-custody
      </footer>
    </div>
  )
}

export default App
