import React, { useEffect, useState } from 'react'
import { fetchCases } from '../services/api'
import type { Case } from '../types'
import { CreateCaseModal } from './CreateCaseModal'

interface CaseListProps {
  onSelectCase: (caseId: number) => void
}

export const CaseList: React.FC<CaseListProps> = ({ onSelectCase }) => {
  const [cases, setCases] = useState<Case[]>([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)
  const [isModalOpen, setIsModalOpen] = useState(false)
  const [searchQuery, setSearchQuery] = useState('')

  const loadCases = async () => {
    setLoading(true)
    setError(null)
    try {
      const data = await fetchCases()
      setCases(data)
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : 'Failed to fetch cases')
    } finally {
      setLoading(false)
    }
  }

  useEffect(() => {
    let cancelled = false
    fetchCases()
      .then((data) => {
        if (!cancelled) {
          setCases(data)
          setError(null)
          setLoading(false)
        }
      })
      .catch((err: unknown) => {
        if (!cancelled) {
          setError(err instanceof Error ? err.message : 'Failed to fetch cases')
          setLoading(false)
        }
      })
    return () => {
      cancelled = true
    }
  }, [])

  const handleCaseCreated = (newCase: Case) => {
    setCases([newCase, ...cases])
    onSelectCase(newCase.id)
  }

  const filteredCases = cases.filter(
    (c) =>
      c.case_name.toLowerCase().includes(searchQuery.toLowerCase()) ||
      c.case_number.toLowerCase().includes(searchQuery.toLowerCase())
  )

  return (
    <div className="space-y-6">
      {/* Top action bar */}
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-4">
        <div>
          <h2 className="text-2xl font-bold text-slate-100">Investigation Cases</h2>
          <p className="text-xs text-slate-400">
            Select an active case to manage evidence assets, or create a new investigation vault.
          </p>
        </div>
        <button
          onClick={() => setIsModalOpen(true)}
          className="px-4 py-2 bg-indigo-600 hover:bg-indigo-500 text-white text-sm font-semibold rounded-lg shadow-indigo-500/20 shadow-md transition cursor-pointer self-start sm:self-auto"
        >
          + New Investigation Case
        </button>
      </div>

      {/* Filter input */}
      <div className="flex items-center gap-3">
        <input
          type="text"
          value={searchQuery}
          onChange={(e) => setSearchQuery(e.target.value)}
          placeholder="Filter by case name or case number..."
          className="w-full sm:max-w-md bg-slate-900 border border-slate-800 rounded-lg px-3.5 py-2 text-xs text-slate-100 focus:outline-none focus:border-indigo-500"
        />
        <button
          onClick={loadCases}
          className="px-3 py-2 bg-slate-900 hover:bg-slate-800 border border-slate-800 text-slate-300 text-xs font-medium rounded-lg"
        >
          Refresh
        </button>
      </div>

      {error && (
        <div className="p-4 bg-rose-950/40 border border-rose-800 rounded-lg text-rose-300 text-sm">
          {error}
        </div>
      )}

      {loading ? (
        <div className="bg-slate-900 border border-slate-800 rounded-xl p-12 text-center text-slate-400">
          Loading investigation cases...
        </div>
      ) : filteredCases.length === 0 ? (
        <div className="bg-slate-900 border border-slate-800 rounded-xl p-12 text-center text-slate-400 space-y-3">
          <p className="text-base font-semibold text-slate-200">No cases found</p>
          <p className="text-xs text-slate-500">
            {searchQuery ? 'Try adjusting your search filter.' : 'Initialize your first investigation case to begin ingesting evidence.'}
          </p>
          <button
            onClick={() => setIsModalOpen(true)}
            className="px-4 py-2 bg-indigo-600 hover:bg-indigo-500 text-white text-xs font-medium rounded-lg"
          >
            Create First Case
          </button>
        </div>
      ) : (
        <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-4">
          {filteredCases.map((c) => (
            <div
              key={c.id}
              onClick={() => onSelectCase(c.id)}
              className="bg-slate-900 border border-slate-800 hover:border-indigo-500/50 rounded-xl p-5 shadow-lg transition-all cursor-pointer flex flex-col justify-between space-y-4 group"
            >
              <div>
                <div className="flex items-center justify-between gap-2 mb-2">
                  <span className="font-mono text-xs px-2 py-0.5 rounded bg-indigo-500/10 text-indigo-400 border border-indigo-500/20">
                    {c.case_number}
                  </span>
                  <span className="text-[10px] font-bold uppercase px-2 py-0.5 rounded bg-emerald-950 text-emerald-400 border border-emerald-800">
                    {c.status}
                  </span>
                </div>
                <h3 className="font-bold text-slate-100 group-hover:text-indigo-400 transition text-base">
                  {c.case_name}
                </h3>
                <p className="text-xs text-slate-400 mt-2 line-clamp-2">
                  {c.description || 'No description provided.'}
                </p>
              </div>

              <div className="pt-3 border-t border-slate-800/80 flex items-center justify-between text-xs text-slate-400 font-mono">
                <span>{c.evidence_count} evidence item{c.evidence_count === 1 ? '' : 's'}</span>
                <span className="text-indigo-400 font-medium group-hover:translate-x-1 transition-transform">
                  Open Vault →
                </span>
              </div>
            </div>
          ))}
        </div>
      )}

      {/* Modal */}
      <CreateCaseModal
        isOpen={isModalOpen}
        onClose={() => setIsModalOpen(false)}
        onCaseCreated={handleCaseCreated}
      />
    </div>
  )
}
