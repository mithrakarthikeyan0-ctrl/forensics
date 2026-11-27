"""API v1 router registry combining all feature routes."""

from fastapi import APIRouter
from app.api.v1.endpoints import cases, evidence, health

api_router = APIRouter()
api_router.include_router(health.router, tags=["Health"])
api_router.include_router(cases.router, tags=["Cases"])
api_router.include_router(evidence.router, tags=["Evidence"])
