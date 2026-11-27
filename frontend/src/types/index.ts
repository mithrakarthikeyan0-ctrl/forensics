/**
 * Forensic Framework TypeScript Interfaces
 */

export interface HealthResponse {
  status: string
  app_name: string
  version: string
  database: string
  timestamp: string
}

export interface Case {
  id: number
  case_number: string
  case_name: string
  description?: string
  status: string
  created_at: string
  updated_at: string
  evidence_count: number
}

export interface CaseDetail extends Case {
  evidence_items: Evidence[]
}

export interface CaseCreate {
  case_name: string
  case_number?: string
  description?: string
  status?: string
}

export interface Evidence {
  id: number
  case_id: number
  original_filename: string
  stored_filename: string
  file_type: 'IMAGE' | 'VIDEO' | 'AUDIO' | 'DOCUMENT' | 'LOG' | string
  file_size: number
  mime_type: string
  sha256_hash: string
  source_device?: string
  original_timestamp?: string
  extracted_metadata?: Record<string, unknown>
  processing_status: string
  uploaded_at: string
}

export interface EvidenceVerifyResult {
  evidence_id: number
  original_filename: string
  stored_filename: string
  original_sha256: string
  recalculated_sha256: string
  integrity_status: string
  matches: boolean
  verified_at: string
  message: string
}

export interface Provenance {
  id: number
  evidence_id: number
  acquisition_method: string
  acquisition_timestamp: string
  source_description?: string
  transformation_history: Array<Record<string, unknown>>
  integrity_status: string
}
