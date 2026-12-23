"""Load criteria PDFs into request-local images; never place bytes in state."""

import asyncio
import io
import os
from dataclasses import dataclass
from threading import Lock
from urllib.parse import quote

import httpx
import pypdfium2 as pdfium
from pydantic import JsonValue

from ....common.constants import (
    MAX_IMAGES,
    MAX_TOTAL_BYTES,
    SOURCE_MARKING_SCHEME,
    SOURCE_QUESTION_IMAGES,
)
from ....common.images import MAX_EDGE, LoadedImage, downscale_and_encode


# PDFium is not thread-safe. Serialize native rendering across worker threads.
_PDF_RENDER_LOCK = Lock()


# Example returned by load_materials() for a one-page question PDF.
# Dimensions, byte size, document ID, and paths below are illustrative.
#
# prepared = PreparedMaterials(
#     images=[
#         LoadedImage(
#             image_id="question_images:doc-123:page:1",
#             role="question_images",
#             filename="doc-123-page-1.png",
#             mime="image/png",
#             width=1200,
#             height=1600,
#             byte_size=85000,
#             data_url="data:image/png;base64,...",  # Content sent to the model.
#         ),
#     ],
#     manifest={
#         "question_images:doc-123:page:1": {  # Same ID as the image above.
#             "role": "question_images",
#             "document_id": "doc-123",  # Existing Supabase document record.
#             "page_number": 1,  # One-based page number in the source PDF.
#             "storage_bucket": "homework-files",
#             "file_path": "homework/example/questions.pdf",  # Inside the bucket.
#             "file_name": "questions.pdf",
#             "checksum": "...",  # Metadata copied from the document record.
#         },
#     },
# )
#
# Each additional page gets another image and matching manifest entry.
# Marking-scheme pages use role "marking_scheme" and their own document ID.
# prepared.images stays in memory; only manifest metadata belongs in the artifact.
# With no supplied PDFs, both collections are empty.
@dataclass
class PreparedMaterials:
    images: list[LoadedImage]
    manifest: dict[str, dict[str, JsonValue]]


def _render_pdf(raw: bytes, remaining_pages: int) -> list[bytes]:
    with _PDF_RENDER_LOCK, pdfium.PdfDocument(raw) as pdf:
        if not len(pdf) or len(pdf) > remaining_pages:
            raise ValueError(f"Criteria PDFs must contain between 1 and {MAX_IMAGES} pages in total")
        pages = []
        for index in range(len(pdf)):
            page = pdf[index]
            try:
                width, height = page.get_size()
                bitmap = page.render(scale=MAX_EDGE / max(width, height))
                try:
                    image = bitmap.to_pil()
                    try:
                        output = io.BytesIO()
                        image.save(output, format="PNG")
                        pages.append(output.getvalue())
                    finally:
                        image.close()
                finally:
                    bitmap.close()
            finally:
                page.close()
        return pages


async def load_materials(
    inputs: dict[str, JsonValue], *, client: httpx.AsyncClient,
) -> PreparedMaterials:
    """Download only supplied criteria, preserving document and page identity.

    The caller owns the HTTP client and must keep this result outside graph state.
    Submission IDs are intentionally ignored. Text-only inputs need no storage
    connection. Image IDs remain stable for a document's role, identity, and page.
    """
    prepared = PreparedMaterials(images=[], manifest={})
    documents = [
        (SOURCE_QUESTION_IMAGES, inputs.get("question_document")),
        (SOURCE_MARKING_SCHEME, inputs.get("marking_scheme")),
    ]
    if not any(document is not None for _, document in documents):
        return prepared

    bucket = inputs.get("storage_bucket")
    if not isinstance(bucket, str) or not bucket.strip() or "/" in bucket:
        raise ValueError("A storage bucket name is required for criteria PDFs")
    base_url = os.getenv("SUPABASE_URL", "").rstrip("/")
    key = os.getenv("SUPABASE_SERVICE_ROLE_KEY", "")
    if not base_url or not key:
        raise RuntimeError("Supabase storage configuration is missing")

    downloaded_bytes = 0
    for role, document in documents:
        if document is None:
            continue
        if not isinstance(document, dict):
            raise ValueError("Criteria document references must be objects")
        document_id = document.get("id")
        path = document.get("file_path")
        if not isinstance(document_id, str) or not document_id.strip():
            raise ValueError("Criteria document ID is required")
        if (
            not isinstance(path, str) or not path.strip() or path.startswith("/")
            or any(part in (".", "..") for part in path.split("/"))
        ):
            raise ValueError("Criteria document storage path is invalid")
        if document.get("content_type") not in (None, "application/pdf"):
            raise ValueError("Criteria documents must be PDFs")

        url = f"{base_url}/storage/v1/object/{quote(bucket, safe='')}/{quote(path, safe='/')}"
        headers = {"Authorization": f"Bearer {key}", "apikey": key}
        raw = bytearray()
        async with client.stream("GET", url, headers=headers, timeout=30) as response:
            response.raise_for_status()
            async for chunk in response.aiter_bytes():
                downloaded_bytes += len(chunk)
                if downloaded_bytes > MAX_TOTAL_BYTES:
                    raise ValueError("Criteria PDF downloads exceed the total byte limit")
                raw.extend(chunk)
        pages = await asyncio.to_thread(_render_pdf, bytes(raw), MAX_IMAGES - len(prepared.images))
        for page_number, page_bytes in enumerate(pages, start=1):
            image_id = f"{role}:{document_id}:page:{page_number}"
            data_url, mime, width, height = downscale_and_encode(page_bytes, "image/png")
            prepared.images.append(LoadedImage(
                image_id=image_id, role=role, filename=f"{document_id}-page-{page_number}.png",
                mime=mime, width=width, height=height,
                byte_size=len(page_bytes), data_url=data_url,
            ))
            prepared.manifest[image_id] = {
                "role": role,
                "document_id": document_id,
                "page_number": page_number,
                "storage_bucket": bucket,
                "file_path": path,
                "file_name": document.get("file_name"),
                "checksum": document.get("checksum"),
            }
    return prepared
