"""api: HTTP/process bridge (FastAPI app).

A6: the app's dependencies are explicit.  ``create_app(LiveProviders(...))`` builds an
isolated app; ``AppDeps`` is the per-app container (router/planning/session/providers).
The module-level ``app`` exists only for ``uvicorn api.app:app``.
"""

from .app import AppDeps, app, create_app
from .providers import DEFAULT, LiveProviders

__all__ = [
    "AppDeps",
    "DEFAULT",
    "LiveProviders",
    "app",
    "create_app",
]
