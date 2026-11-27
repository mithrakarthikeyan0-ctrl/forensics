/**
 * Centralized API client for the Forensic Intelligence Framework.
 */

import type {
  Case,
  CaseCreate,
  CaseDetail,
  Evidence,
  EvidenceVerifyResult,
  HealthResponse,
  Provenance,
} from '../types'

export type { HealthResponse }

const API_BASE = import.meta.env.VITE_API_BASE_URL || ''

async function handleResponse<T>(res: Response): Promise<T> {
  if (!res.ok) {
    let errMsg = `Server error ${res.status}: ${res.statusText}`
    try {
      const errJson = await res.json()
      if (errJson.detail) {
        errMsg = typeof errJson.detail === 'string' ? errJson.detail : JSON.stringify(errJson.detail)
      }
    } catch {
      // Ignore json parse error
    }
    throw new Error(errMsg)
  }
  return res.json()
}

export async function fetchHealthStatus(): Promise<HealthResponse> {
  const res = await fetch(`${API_BASE}/api/health`)
  return handleResponse<HealthResponse>(res)
}

export async function fetchCases(): Promise<Case[]> {
  const res = await fetch(`${API_BASE}/api/cases`)
  return handleResponse<Case[]>(res)
}

export async function createCase(data: CaseCreate): Promise<Case> {
  const res = await fetch(`${API_BASE}/api/cases`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(data),
  })
  return handleResponse<Case>(res)
}

export async function fetchCaseDetail(caseId: number): Promise<CaseDetail> {
  const res = await fetch(`${API_BASE}/api/cases/${caseId}`)
  return handleResponse<CaseDetail>(res)
}

export async function uploadEvidence(
  caseId: number,
  file: File,
  sourceDevice?: string,
  sourceDescription?: string
): Promise<Evidence> {
  const formData = new FormData()
  formData.append('file', file)
  if (sourceDevice) formData.append('source_device', sourceDevice)
  if (sourceDescription) formData.append('source_description', sourceDescription)

  const res = await fetch(`${API_BASE}/api/cases/${caseId}/evidence`, {
    method: 'POST',
    body: formData,
  })
  return handleResponse<Evidence>(res)
}

export async function verifyEvidenceIntegrity(evidenceId: number): Promise<EvidenceVerifyResult> {
  const res = await fetch(`${API_BASE}/api/evidence/${evidenceId}/verify`)
  return handleResponse<EvidenceVerifyResult>(res)
}

export async function fetchEvidenceMetadata(evidenceId: number): Promise<Record<string, unknown>> {
  const res = await fetch(`${API_BASE}/api/evidence/${evidenceId}/metadata`)
  return handleResponse<Record<string, unknown>>(res)
}

export async function fetchEvidenceProvenance(evidenceId: number): Promise<Provenance> {
  const res = await fetch(`${API_BASE}/api/evidence/${evidenceId}/provenance`)
  return handleResponse<Provenance>(res)
}

export function getEvidenceDownloadUrl(evidenceId: number): string {
  return `${API_BASE}/api/evidence/${evidenceId}/download`
}
