import React, { useEffect, useState } from 'react'
import { fetchHealthStatus, type HealthResponse } from '../services/api'

export const HealthStatus: React.FC = () => {
  const [health, setHealth] = useState<HealthResponse | null>(null)
  const [loading, setLoading] = useState<boolean>(true)
  const [error, setError] = useState<string | null>(null)

  const checkHealth = async () => {
    setLoading(true)
    setError(null)
    try {
      const data = await fetchHealthStatus()
      setHealth(data)
    } catch (err: unknown) {
      if (err instanceof Error) {
        setError(err.message)
      } else {
        setError('Failed to connect to backend service')
      }
      setHealth(null)
    } finally {
      setLoading(false)
    }
  }

  useEffect(() => {
    let cancelled = false
    fetchHealthStatus()
      .then((data) => {
        if (!cancelled) {
          setHealth(data)
          setError(null)
          setLoading(false)
        }
      })
      .catch((err: unknown) => {
        if (!cancelled) {
          setError(err instanceof Error ? err.message : 'Failed to connect to backend service')
          setHealth(null)
          setLoading(false)
        }
      })
    return () => {
      cancelled = true
    }
  }, [])

  return (
    <div className="bg-slate-900 border border-slate-800 rounded-xl p-6 shadow-xl">
      <div className="flex items-center justify-between pb-4 border-b border-slate-800">
        <div>
          <h2 className="text-xl font-semibold text-slate-100">Backend System Diagnostics</h2>
          <p className="text-sm text-slate-400">Real-time health verification from FastAPI & SQLite</p>
        </div>
        <button
          onClick={checkHealth}
          disabled={loading}
          className="px-4 py-2 bg-indigo-600 hover:bg-indigo-500 disabled:opacity-50 text-white text-sm font-medium rounded-lg transition-colors cursor-pointer"
        >
          {loading ? 'Checking...' : 'Refresh Status'}
        </button>
      </div>

      <div className="mt-6 grid grid-cols-1 md:grid-cols-3 gap-4">
        {/* Service Status */}
        <div className="p-4 bg-slate-950/60 rounded-lg border border-slate-800/80">
          <span className="text-xs uppercase font-medium tracking-wider text-slate-400">API Health</span>
          <div className="mt-2 flex items-center gap-2">
            <span
              className={`inline-block w-3 h-3 rounded-full ${
                health?.status === 'ok'
                  ? 'bg-emerald-500 shadow-emerald-500/50 shadow-md'
                  : loading
                  ? 'bg-amber-400 animate-pulse'
                  : 'bg-rose-500 shadow-rose-500/50 shadow-md'
              }`}
            />
            <span className="font-semibold text-slate-200">
              {loading ? 'Connecting...' : health ? health.status.toUpperCase() : 'OFFLINE'}
            </span>
          </div>
        </div>

        {/* Database Status */}
        <div className="p-4 bg-slate-950/60 rounded-lg border border-slate-800/80">
          <span className="text-xs uppercase font-medium tracking-wider text-slate-400">SQLite Database</span>
          <div className="mt-2 flex items-center gap-2">
            <span
              className={`inline-block w-3 h-3 rounded-full ${
                health?.database === 'connected'
                  ? 'bg-emerald-500 shadow-emerald-500/50 shadow-md'
                  : loading
                  ? 'bg-amber-400 animate-pulse'
                  : 'bg-rose-500 shadow-rose-500/50 shadow-md'
              }`}
            />
            <span className="font-semibold text-slate-200">
              {loading ? 'Checking...' : health?.database || 'DISCONNECTED'}
            </span>
          </div>
        </div>

        {/* Framework Version */}
        <div className="p-4 bg-slate-950/60 rounded-lg border border-slate-800/80">
          <span className="text-xs uppercase font-medium tracking-wider text-slate-400">API Version</span>
          <div className="mt-2">
            <span className="font-mono text-sm font-semibold text-indigo-400">
              v{health?.version || '0.1.0'}
            </span>
          </div>
        </div>
      </div>

      {/* Error or Details banner */}
      {error && (
        <div className="mt-4 p-4 bg-rose-950/40 border border-rose-800/50 rounded-lg text-rose-300 text-sm">
          <strong>Connection Notice:</strong> {error}. Ensure the FastAPI server is running at{' '}
          <code className="bg-rose-900/40 px-1 py-0.5 rounded font-mono">http://127.0.0.1:8000</code>.
        </div>
      )}

      {health && (
        <div className="mt-4 p-3 bg-slate-950/40 rounded border border-slate-800/50 flex flex-wrap items-center justify-between text-xs text-slate-400">
          <span>Project: <strong className="text-slate-300">{health.app_name}</strong></span>
          <span>Last Verified: <strong className="text-slate-300">{new Date(health.timestamp).toLocaleString()}</strong></span>
        </div>
      )}
    </div>
  )
}
