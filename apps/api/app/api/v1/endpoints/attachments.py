from app.api.deps import get_current_user
from app.db.session import get_db
from app.models.user import UserModel
from app.schemas.attachment import (
    AttachmentResponse,
    ChunkedUploadInitRequest,
    ChunkedUploadInitResponse,
    ChunkedUploadPartResponse,
)
from app.services.attachment import AttachmentService
from fastapi import APIRouter, Depends, File, UploadFile
from novelova_core.exceptions import NotFoundError
from novelova_core.models import ApiResponse
from sqlalchemy.ext.asyncio import AsyncSession

router = APIRouter()


@router.post("/upload", response_model=ApiResponse[AttachmentResponse])
async def upload_attachment(
    file: UploadFile = File(...),
    current_user: UserModel = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Upload a file or image to Cloudflare R2 storage, creating an unclaimed attachment record."""
    attachment, presigned_url = await AttachmentService.upload_file(file, db)
    return ApiResponse(
        data=AttachmentResponse(
            id=attachment.id,
            filename=attachment.filename,
            content_type=attachment.content_type,
            size=attachment.size,
            claimed_at=attachment.claimed_at,
            url=presigned_url,
            created_at=attachment.created_at,
        ),
        message="Attachment uploaded successfully",
    )


@router.post("/uploads/init", response_model=ApiResponse[ChunkedUploadInitResponse])
async def init_chunked_upload(
    payload: ChunkedUploadInitRequest,
    current_user: UserModel = Depends(get_current_user),
):
    """Start a chunked upload session for large files (avoids reverse-proxy body/timeout limits)."""
    result = await AttachmentService.init_chunked_upload(
        filename=payload.filename,
        content_type=payload.content_type,
        total_size=payload.total_size,
        total_chunks=payload.total_chunks,
        user_id=current_user.id,
    )
    return ApiResponse(
        data=ChunkedUploadInitResponse(**result),
        message="Chunked upload session initialized",
    )


@router.post(
    "/uploads/{upload_id}/chunks/{chunk_index}",
    response_model=ApiResponse[ChunkedUploadPartResponse],
)
async def upload_chunk(
    upload_id: str,
    chunk_index: int,
    file: UploadFile = File(...),
    current_user: UserModel = Depends(get_current_user),
):
    """Upload a single chunk belonging to an active chunked upload session."""
    received_bytes = await AttachmentService.save_upload_chunk(
        upload_id=upload_id,
        chunk_index=chunk_index,
        chunk_file=file,
        user_id=current_user.id,
    )
    return ApiResponse(
        data=ChunkedUploadPartResponse(
            upload_id=upload_id,
            chunk_index=chunk_index,
            received_bytes=received_bytes,
        ),
        message="Chunk uploaded",
    )


@router.post(
    "/uploads/{upload_id}/complete",
    response_model=ApiResponse[AttachmentResponse],
)
async def complete_chunked_upload(
    upload_id: str,
    current_user: UserModel = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Finalize a chunked upload, assemble the file, persist to R2, and create an Attachment."""
    attachment, presigned_url = await AttachmentService.complete_chunked_upload(
        upload_id=upload_id,
        user_id=current_user.id,
        db=db,
    )
    return ApiResponse(
        data=AttachmentResponse(
            id=attachment.id,
            filename=attachment.filename,
            content_type=attachment.content_type,
            size=attachment.size,
            claimed_at=attachment.claimed_at,
            url=presigned_url,
            created_at=attachment.created_at,
        ),
        message="Attachment uploaded successfully",
    )


@router.delete("/uploads/{upload_id}", response_model=ApiResponse[dict])
async def abort_chunked_upload(
    upload_id: str,
    current_user: UserModel = Depends(get_current_user),
):
    """Abort an in-progress chunked upload and clean up temporary chunks."""
    await AttachmentService.abort_chunked_upload(
        upload_id=upload_id,
        user_id=current_user.id,
    )
    return ApiResponse(
        data={"upload_id": upload_id, "aborted": True},
        message="Chunked upload aborted",
    )


@router.get("/{attachment_id}", response_model=ApiResponse[AttachmentResponse])
async def get_attachment(
    attachment_id: str,
    current_user: UserModel = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Retrieve attachment metadata along with a fresh presigned access URL."""
    attachment = await AttachmentService.get_attachment_by_id(attachment_id, db)
    if not attachment:
        raise NotFoundError(f"Attachment '{attachment_id}' not found")

    presigned_url = AttachmentService.get_presigned_url(attachment)
    return ApiResponse(
        data=AttachmentResponse(
            id=attachment.id,
            filename=attachment.filename,
            content_type=attachment.content_type,
            size=attachment.size,
            claimed_at=attachment.claimed_at,
            url=presigned_url,
            created_at=attachment.created_at,
        ),
        message="Attachment retrieved",
    )


@router.get("/{attachment_id}/content")
async def get_attachment_content(
    attachment_id: str,
    db: AsyncSession = Depends(get_db),
):
    """Serve attachment file content directly for image preview and downloads."""
    from fastapi.responses import FileResponse, RedirectResponse

    attachment = await AttachmentService.get_attachment_by_id(attachment_id, db)
    if not attachment:
        raise NotFoundError(f"Attachment '{attachment_id}' not found")

    local_path = AttachmentService.get_local_file_path(attachment.key)
    if local_path.is_file():
        return FileResponse(
            path=str(local_path),
            media_type=attachment.content_type,
            filename=attachment.filename,
        )

    presigned = AttachmentService.get_presigned_url(attachment)
    if presigned and not presigned.endswith(f"/attachments/{attachment_id}/content"):
        return RedirectResponse(url=presigned)

    raise NotFoundError("Attachment content file not found")
