import React from 'react'

interface MetadataModalProps {
  isOpen: boolean
  onClose: () => void
  filename: string
  fileType: string
  sha256: string
  metadata: Record<string, unknown> | null
}

export const MetadataModal: React.FC<MetadataModalProps> = ({
  isOpen,
  onClose,
  filename,
  fileType,
  sha256,
  metadata,
}) => {
  if (!isOpen) return null

  return (
    <div className="fixed inset-0 z-50 bg-black/75 backdrop-blur-sm flex items-center justify-center p-4">
      <div className="bg-slate-900 border border-slate-800 rounded-2xl w-full max-w-2xl max-h-[85vh] flex flex-col shadow-2xl">
        <div className="flex items-center justify-between p-5 border-b border-slate-800">
          <div>
            <div className="flex items-center gap-2">
              <span className="text-xs px-2 py-0.5 rounded bg-indigo-500/20 text-indigo-400 font-bold">
                {fileType}
              </span>
              <h2 className="text-lg font-bold text-slate-100">{filename}</h2>
            </div>
            <p className="text-xs text-slate-400 font-mono mt-1 break-all">SHA-256: {sha256}</p>
          </div>
          <button
            onClick={onClose}
            className="text-slate-400 hover:text-slate-200 text-lg px-2 py-1 rounded"
          >
            ✕
          </button>
        </div>

        <div className="p-5 overflow-y-auto space-y-4 text-xs font-mono">
          {metadata && Object.keys(metadata).length > 0 ? (
            <div className="bg-slate-950 rounded-lg p-4 border border-slate-800 overflow-x-auto">
              <pre className="text-emerald-400">
                {JSON.stringify(metadata, null, 2)}
              </pre>
            </div>
          ) : (
            <div className="text-center py-8 text-slate-500">
              No additional metadata found in file headers.
            </div>
          )}
        </div>

        <div className="p-4 border-t border-slate-800 flex justify-end">
          <button
            onClick={onClose}
            className="px-4 py-2 bg-slate-800 hover:bg-slate-700 text-slate-200 text-xs font-medium rounded-lg"
          >
            Close Viewer
          </button>
        </div>
      </div>
    </div>
  )
}
