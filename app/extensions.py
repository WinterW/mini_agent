"""Optional service extension loading."""

from __future__ import annotations

import importlib
import logging
from collections.abc import Iterable

from fastapi import APIRouter, FastAPI

from .config import get_settings

logger = logging.getLogger(__name__)


def include_service_modules(app: FastAPI, specs: Iterable[str] | None = None) -> list[str]:
    """Include routers declared as ``module:attribute`` service extension specs."""
    module_specs = list(specs) if specs is not None else get_settings().service_modules
    included: list[str] = []
    for spec in module_specs:
        router = _load_router(spec)
        app.include_router(router)
        included.append(spec)
        logger.info("included service module: %s", spec)
    return included


def _load_router(spec: str) -> APIRouter:
    module_name, sep, attr_name = spec.partition(":")
    if not module_name or sep != ":" or not attr_name:
        raise ValueError(f"SERVICE_MODULES entries must use module:attribute syntax: {spec}")

    module = importlib.import_module(module_name)
    router = getattr(module, attr_name)
    if not isinstance(router, APIRouter):
        raise TypeError(f"{spec} is not a FastAPI APIRouter")
    return router
