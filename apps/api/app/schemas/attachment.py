from datetime import datetime

from novelova_core.models import BaseSchema
from pydantic import Field


class AttachmentResponse(BaseSchema):
    id: str
    filename: str
    content_type: str
    size: int
    claimed_at: datetime | None = None
    url: str
    created_at: datetime


class ChunkedUploadInitRequest(BaseSchema):
    filename: str = Field(..., min_length=1, max_length=512)
    content_type: str = Field(default="application/octet-stream", max_length=255)
    total_size: int = Field(..., gt=0)
    total_chunks: int = Field(..., ge=1, le=500)


class ChunkedUploadInitResponse(BaseSchema):
    upload_id: str
    chunk_size: int


class ChunkedUploadPartResponse(BaseSchema):
    upload_id: str
    chunk_index: int
    received_bytes: int
