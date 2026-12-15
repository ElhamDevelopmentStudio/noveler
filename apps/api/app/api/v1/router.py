from app.api.v1.endpoints import (
    api_tokens,
    arena,
    attachments,
    auth,
    background_jobs,
    characters,
    colab,
    continuity,
    health,
    kaggle,
    local_inference,
    notifications,
    preflight,
    project_jobs,
    projects,
    pronunciation,
    pronunciation_lab,
    scheduler,
    sfx,
    sfx_creation,
    sfx_design,
    speech_to_text,
    tagged_dataset,
    tagging,
    telegram,
    voice_design,
    voices,
)
from fastapi import APIRouter

api_router = APIRouter()
api_router.include_router(health.router, tags=["Health"])
api_router.include_router(auth.router, prefix="/auth", tags=["Auth"])
api_router.include_router(background_jobs.router, prefix="/jobs", tags=["Background Jobs"])
api_router.include_router(notifications.router, prefix="/notifications", tags=["Notifications"])
api_router.include_router(telegram.router, prefix="/profile/telegram", tags=["Telegram"])
api_router.include_router(kaggle.router, prefix="/profile/kaggle", tags=["Kaggle"])
api_router.include_router(colab.router, prefix="/profile/colab", tags=["Colab"])
api_router.include_router(api_tokens.router, prefix="/profile/api-tokens", tags=["API Tokens"])
api_router.include_router(attachments.router, prefix="/attachments", tags=["Attachments"])
api_router.include_router(preflight.router, prefix="/preflight", tags=["Manuscript Pre-Flight"])
api_router.include_router(projects.router, prefix="/projects", tags=["Projects"])
api_router.include_router(project_jobs.router, tags=["Project Jobs"])
api_router.include_router(characters.router, tags=["Characters"])
api_router.include_router(continuity.router, tags=["Continuity"])
api_router.include_router(voices.router, prefix="/voices", tags=["Voices"])
api_router.include_router(arena.router, prefix="/arena", tags=["Arena"])
api_router.include_router(
    local_inference.router, prefix="/local-inference", tags=["Local Inference"]
)
api_router.include_router(voice_design.router, tags=["Voice Design"])
api_router.include_router(sfx_creation.router, tags=["SFX Creation"])
api_router.include_router(sfx_design.router, tags=["SFX Design"])
api_router.include_router(sfx.router, prefix="/sfx", tags=["SFX"])
api_router.include_router(speech_to_text.router, tags=["Speech to Text"])
api_router.include_router(pronunciation.router, tags=["Pronunciation"])
api_router.include_router(
    pronunciation_lab.router,
    prefix="/pronunciation-lab",
    tags=["Pronunciation Lab"],
)
api_router.include_router(tagging.router, tags=["Tagging"])
api_router.include_router(tagged_dataset.router, prefix="/exports/tagged", tags=["Dataset Export"])
api_router.include_router(scheduler.router, prefix="/scheduler", tags=["Scheduler"])
