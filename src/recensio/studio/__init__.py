"""Recensio Studio: a developer and operator console for a ledger (extra `[studio]`).

    python -m recensio.studio --store sqlite:///kb.sqlite --reports reports/

or inside any FastAPI app:

    from recensio.studio import mount_studio
    mount_studio(app, ledger, prefix="/studio", read_only=True)

See `mount_studio` for sign-in, scopes and roles when hosting it.
"""

from recensio.studio.api import (
    DEFAULT_ATTENTION,
    StudioSettings,
    build_studio_router,
    default_presets,
)
from recensio.studio.app import mount_studio
from recensio.studio.demo import build_demo, demo_extractor

__all__ = [
    "DEFAULT_ATTENTION",
    "StudioSettings",
    "build_demo",
    "build_studio_router",
    "default_presets",
    "demo_extractor",
    "mount_studio",
]
