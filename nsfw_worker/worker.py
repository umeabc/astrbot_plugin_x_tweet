"""Minimal external NSFW worker for astrbot_plugin_x_tweet.

Run:
    pip install -r requirements.txt
    NSFW_WORKER_TOKEN=change-me uvicorn worker:app --host 127.0.0.1 --port 9000

The worker receives base64 image bytes from the plugin and returns a compact
verdict.  It intentionally stays outside the AstrBot plugin process so the
model/runtime can be deployed independently.
"""

from __future__ import annotations

import base64
import binascii
import os
from functools import lru_cache
from typing import Any

from fastapi import FastAPI, Header, HTTPException
from pydantic import BaseModel, Field

try:
    from opennsfw_onnx import NSFWClassifier
    from opennsfw_onnx.errors import ImageDecodeError
except ImportError:  # handled at request time with a clear 503
    NSFWClassifier = None  # type: ignore[assignment]

    class ImageDecodeError(Exception):
        """Placeholder used when opennsfw-onnx is not installed."""

app = FastAPI(title="AstrBot X Tweet NSFW Worker", version="1.0.0")
_MAX_BYTES = 25 * 1024 * 1024


class ModerateRequest(BaseModel):
    image_base64: str
    mime_type: str = "image/jpeg"
    model: str = "opennsfw"
    parameters: dict[str, Any] = Field(default_factory=dict)
    threshold: float = 0.8
    tweet_id: str | None = None


def _require_auth(authorization: str | None) -> None:
    expected = os.environ.get("NSFW_WORKER_TOKEN", "").strip()
    if expected and authorization != f"Bearer {expected}":
        raise HTTPException(status_code=401, detail="invalid worker token")


@lru_cache(maxsize=4)
def _classifier(
    model_path: str | None,
    providers: tuple[str, ...],
    jpeg_reencode: bool,
    threads: int | None,
    threshold: float,
):
    if NSFWClassifier is None:
        raise RuntimeError(
            "opennsfw-onnx is not installed; run pip install -r requirements.txt"
        )
    return NSFWClassifier(
        model_path=model_path,
        providers=list(providers) or None,
        jpeg_reencode=jpeg_reencode,
        intra_op_num_threads=threads,
        threshold=threshold,
    )


@app.get("/health")
def health() -> dict[str, Any]:
    return {"ok": True, "model_runtime": NSFWClassifier is not None}


@app.post("/moderate")
def moderate(
    request: ModerateRequest,
    authorization: str | None = Header(default=None),
) -> dict[str, Any]:
    _require_auth(authorization)
    if NSFWClassifier is None:
        raise HTTPException(
            status_code=503,
            detail="opennsfw-onnx is not installed; run pip install -r requirements.txt",
        )
    if request.model not in ("opennsfw", "opennsfw-onnx"):
        raise HTTPException(status_code=400, detail="unsupported model")
    if not 0.0 <= request.threshold <= 1.0:
        raise HTTPException(status_code=400, detail="threshold must be 0..1")

    encoded = request.image_base64.strip()
    if not encoded:
        raise HTTPException(status_code=400, detail="empty image")
    if len(encoded) > _MAX_BYTES * 2:
        raise HTTPException(status_code=413, detail="image too large")
    try:
        data = base64.b64decode(encoded, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise HTTPException(status_code=400, detail="invalid base64") from exc
    if len(data) > _MAX_BYTES:
        raise HTTPException(status_code=413, detail="image too large")

    params = request.parameters or {}
    model_path = params.get("model_path") or None
    providers = params.get("providers") or []
    if not isinstance(providers, list) or not all(
        isinstance(item, str) for item in providers
    ):
        raise HTTPException(status_code=400, detail="providers must be a list of strings")
    jpeg_reencode = bool(params.get("jpeg_reencode", True))
    threads = params.get("intra_op_num_threads")
    if threads is not None:
        try:
            threads = int(threads)
        except (TypeError, ValueError) as exc:
            raise HTTPException(
                status_code=400, detail="intra_op_num_threads must be an integer"
            ) from exc

    try:
        classifier = _classifier(
            model_path,
            tuple(providers),
            jpeg_reencode,
            threads,
            float(request.threshold),
        )
        prediction = classifier.classify(data)
    except ImageDecodeError as exc:
        raise HTTPException(status_code=422, detail="unsupported image data") from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001 - return a stable worker error
        raise HTTPException(status_code=500, detail=f"classification failed: {exc}") from exc

    return {
        "safe": prediction.nsfw < request.threshold,
        "score": prediction.nsfw,
        "sfw": prediction.sfw,
        "labels": ["nsfw"] if prediction.nsfw >= request.threshold else ["sfw"],
        "model": request.model,
        "threshold": request.threshold,
        "reason": "nsfw" if prediction.nsfw >= request.threshold else "safe",
    }
