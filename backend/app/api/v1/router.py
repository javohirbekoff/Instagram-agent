from fastapi import APIRouter

from app.api.v1 import activity, admin, agent, auth, autopilot, content, health, instagram, replies, settings

api_router = APIRouter(prefix="/api/v1")
api_router.include_router(auth.router)
api_router.include_router(admin.router)
api_router.include_router(content.router)
api_router.include_router(settings.router)
api_router.include_router(instagram.router)
api_router.include_router(activity.router)
api_router.include_router(autopilot.router)
api_router.include_router(agent.router)
api_router.include_router(replies.router)
api_router.include_router(health.router)  # /api/v1/health, /api/v1/ready
