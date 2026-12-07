import posixpath
import re
from uuid import uuid4

import boto3
from botocore.config import Config

from connect_api.config import Settings, get_settings
from connect_api.schemas import PresignUploadOut

ALLOWED_UPLOAD_MIME_TYPES = frozenset(
    {
        "image/png",
        "image/jpeg",
        "image/gif",
        "image/webp",
        "application/pdf",
        "text/plain",
        "text/csv",
        "application/json",
        "application/zip",
    }
)


def sanitize_filename(filename: str) -> str:
    base = posixpath.basename(filename.replace("\\", "/")).strip()
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", base).strip("._")
    return (cleaned or "upload.bin")[:120]


def create_presigned_upload(
    *,
    workspace_id: str,
    filename: str,
    content_type: str,
    size_bytes: int,
    settings: Settings | None = None,
) -> PresignUploadOut:
    cfg = settings or get_settings()
    normalized_mime = content_type.split(";", 1)[0].strip().lower()
    if normalized_mime not in ALLOWED_UPLOAD_MIME_TYPES:
        raise ValueError(f"Unsupported file MIME type: {normalized_mime}")

    if size_bytes <= 0 or size_bytes > cfg.upload_max_bytes:
        raise ValueError(
            f"File size must be between 1 and {cfg.upload_max_bytes} bytes"
        )

    safe_name = sanitize_filename(filename)
    key = f"workspaces/{workspace_id}/uploads/{uuid4()}/{safe_name}"

    endpoint = cfg.minio_public_endpoint or cfg.minio_endpoint
    s3_client = boto3.client(
        "s3",
        endpoint_url=endpoint,
        aws_access_key_id=cfg.minio_access_key,
        aws_secret_access_key=cfg.minio_secret_key,
        region_name=cfg.minio_region,
        config=Config(signature_version="s3v4", s3={"addressing_style": "path"}),
    )

    upload_url = s3_client.generate_presigned_url(
        "put_object",
        Params={
            "Bucket": cfg.minio_bucket,
            "Key": key,
            "ContentType": normalized_mime,
        },
        ExpiresIn=cfg.upload_presign_ttl_seconds,
    )
    get_url = s3_client.generate_presigned_url(
        "get_object",
        Params={
            "Bucket": cfg.minio_bucket,
            "Key": key,
        },
        ExpiresIn=86400,
    )

    return PresignUploadOut(
        key=key,
        filename=safe_name,
        content_type=normalized_mime,
        size_bytes=size_bytes,
        upload_url=upload_url,
        get_url=get_url,
        expires_in=cfg.upload_presign_ttl_seconds,
    )
