from typing import Any, Dict, Optional

from fastapi.responses import Response
from pydantic import BaseModel
from pydantic_core import to_json

from models.canonical.constants import PLATFORM


def make_envelope(
    username: str,
    data: Any,
    legacy: Optional[Any] = None,
    cached: bool = False,
    status: str = "success",
    message: str = "retrieved",
    platform: str = PLATFORM,
) -> Dict[str, Any]:
    envelope: Dict[str, Any] = {}
    if legacy is not None:
        envelope.update(legacy.model_dump() if isinstance(legacy, BaseModel) else dict(legacy))
    envelope.setdefault("status", status)
    envelope.setdefault("message", message)
    envelope["platform"] = platform
    envelope["username"] = username
    envelope["cached"] = cached
    envelope["data"] = data.model_dump() if isinstance(data, BaseModel) else data
    return envelope


def envelope_response(envelope: Dict[str, Any]) -> Response:
    """Serialise a large envelope directly. Returning the dict makes FastAPI walk
    every value in Python first, which takes about 50 ms for a ten-year heatmap."""
    return Response(to_json(envelope), media_type="application/json")
