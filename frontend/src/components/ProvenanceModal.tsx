import React from 'react'
import type { Provenance } from '../types'

interface ProvenanceModalProps {
  isOpen: boolean
  onClose: () => void
  provenance: Provenance | null
}

export const ProvenanceModal: React.FC<ProvenanceModalProps> = ({
  isOpen,
  onClose,
  provenance,
}) => {
  if (!isOpen || !provenance) return null

  return (
    <div className="fixed inset-0 z-50 bg-black/75 backdrop-blur-sm flex items-center justify-center p-4">
      <div className="bg-slate-900 border border-slate-800 rounded-2xl w-full max-w-2xl max-h-[85vh] flex flex-col shadow-2xl">
        <div className="flex items-center justify-between p-5 border-b border-slate-800">
          <div>
            <h2 className="text-lg font-bold text-slate-100">Chain-of-Custody & Provenance</h2>
            <p className="text-xs text-slate-400">Cryptographic audit log and registration history</p>
          </div>
          <button
            onClick={onClose}
            className="text-slate-400 hover:text-slate-200 text-lg px-2 py-1 rounded"
          >
            ✕
          </button>
        </div>

        <div className="p-5 overflow-y-auto space-y-4 text-xs">
          <div className="grid grid-cols-2 gap-3 bg-slate-950 p-4 rounded-lg border border-slate-800">
            <div>
              <span className="text-slate-400 block mb-1">Acquisition Method:</span>
              <strong className="text-slate-200 font-mono">{provenance.acquisition_method}</strong>
            </div>
            <div>
              <span className="text-slate-400 block mb-1">Integrity Status:</span>
              <span
                className={`inline-block px-2 py-0.5 rounded font-bold uppercase text-[10px] ${
                  provenance.integrity_status === 'verified'
                    ? 'bg-emerald-950 text-emerald-400 border border-emerald-800'
                    : 'bg-rose-950 text-rose-400 border border-rose-800'
                }`}
              >
                {provenance.integrity_status}
              </span>
            </div>
            <div className="col-span-2">
              <span className="text-slate-400 block mb-1">Acquisition Timestamp:</span>
              <span className="text-slate-300 font-mono">
                {new Date(provenance.acquisition_timestamp).toUTCString()}
              </span>
            </div>
            {provenance.source_description && (
              <div className="col-span-2">
                <span className="text-slate-400 block mb-1">Source Notes:</span>
                <span className="text-slate-300">{provenance.source_description}</span>
              </div>
            )}
          </div>

          <div>
            <h4 className="text-sm font-semibold text-slate-200 mb-2">Transformation & Verification Audit Trail</h4>
            <div className="space-y-2">
              {provenance.transformation_history.map((t, idx) => (
                <div
                  key={idx}
                  className="bg-slate-950/80 p-3 rounded-lg border border-slate-800 font-mono text-[11px] space-y-1"
                >
                  <div className="flex items-center justify-between text-indigo-400 font-semibold">
                    <span>{String(t.stage || 'STAGE')} • {String(t.action || 'ACTION')}</span>
                    <span className="text-slate-500">{String(t.timestamp || '')}</span>
                  </div>
                  {Boolean(t.sha256) && (
                    <div className="text-slate-400 break-all">
                      Hash: <span className="text-slate-300">{String(t.sha256)}</span>
                    </div>
                  )}
                  {t.matches !== undefined && (
                    <div className={t.matches ? 'text-emerald-400' : 'text-rose-400'}>
                      Integrity check: {t.matches ? 'MATCH (Verified)' : 'MISMATCH (Compromised)'}
                    </div>
                  )}
                </div>
              ))}
            </div>
          </div>
        </div>

        <div className="p-4 border-t border-slate-800 flex justify-end">
          <button
            onClick={onClose}
            className="px-4 py-2 bg-slate-800 hover:bg-slate-700 text-slate-200 text-xs font-medium rounded-lg"
          >
            Close Provenance
          </button>
        </div>
      </div>
    </div>
  )
}
