"""API v1 router registry combining all feature routes."""

from fastapi import APIRouter
from app.api.v1.endpoints import cases, claims, conflicts, evidence, health, image_search, relationships, temporal

api_router = APIRouter()
api_router.include_router(health.router, tags=["Health"])
api_router.include_router(cases.router, tags=["Cases"])
api_router.include_router(evidence.router, tags=["Evidence"])
api_router.include_router(image_search.router, tags=["Visual Search"])
api_router.include_router(temporal.router, tags=["Temporal Intelligence"])
api_router.include_router(claims.router, tags=["Evidence Claims"])
api_router.include_router(relationships.router, tags=["Evidence Relationships"])
api_router.include_router(conflicts.router, tags=["Conflict Assessments"])
