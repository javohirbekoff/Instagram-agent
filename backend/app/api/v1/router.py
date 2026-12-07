from fastapi import APIRouter

from app.api.v1 import admin, auth, health

api_router = APIRouter(prefix="/api/v1")
api_router.include_router(auth.router)
api_router.include_router(admin.router)
api_router.include_router(health.router)  # /api/v1/health, /api/v1/ready
