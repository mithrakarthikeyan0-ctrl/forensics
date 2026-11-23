/**
 * API service layer for communicating with the FastAPI backend.
 */

export interface HealthResponse {
  status: string
  app_name: string
  version: string
  database: string
  timestamp: string
}

// In development, the Vite server proxies /api to http://127.0.0.1:8000
const API_BASE_URL = import.meta.env.VITE_API_BASE_URL || ''

export async function fetchHealthStatus(): Promise<HealthResponse> {
  const response = await fetch(`${API_BASE_URL}/api/v1/health`)
  if (!response.ok) {
    throw new Error(`Backend returned status ${response.status}: ${response.statusText}`)
  }
  return response.json()
}
