# @file      document_service.py
# @brief     Stores and extracts simple project documents.
# @author    Dipesh Karmakar <dipesh.karmakar@gmail.com>
# @date      2026-12-27
# @version   1.0.0
# @copyright Copyright (c) 2026 Dipesh Karmakar. All rights reserved.
# @license   GPL3

import hashlib
import os
import uuid

from docx import Document as WordDocument
from fastapi import HTTPException, UploadFile
from pypdf import PdfReader

from app.config import settings


SUPPORTED_EXTENSIONS = {".pdf", ".txt", ".md", ".csv", ".docx"}


def extract_pdf_pages(stored_name: str) -> list[tuple[int, str]]:
    reader = PdfReader(os.path.join(settings.document_storage, stored_name))
    return [(number, page.extract_text() or "") for number, page in enumerate(reader.pages, start=1)]


def save_document(file: UploadFile) -> tuple[str, str, int, str]:
    name = os.path.basename(file.filename or "document")
    extension = os.path.splitext(name)[1].lower()
    if extension not in SUPPORTED_EXTENSIONS:
        raise HTTPException(status_code=400, detail="Unsupported document type")

    content = file.file.read()
    max_size = settings.max_document_size_mb * 1024 * 1024
    if len(content) > max_size:
        raise HTTPException(
            status_code=413,
            detail=f"Document exceeds {settings.max_document_size_mb} MB",
        )

    checksum = hashlib.sha256(content).hexdigest()
    stored_name = f"{uuid.uuid4().hex}{extension}"
    storage_path = settings.document_storage
    os.makedirs(storage_path, exist_ok=True)

    full_path = os.path.join(storage_path, stored_name)
    with open(full_path, "wb") as output:
        output.write(content)

    mime_type = file.content_type or "application/octet-stream"
    return stored_name, mime_type, len(content), checksum


def extract_document_text(stored_name: str, original_name: str) -> str:
    full_path = os.path.join(settings.document_storage, stored_name)
    extension = os.path.splitext(original_name)[1].lower()

    if extension == ".pdf":
        return "\n".join(text for _, text in extract_pdf_pages(stored_name))

    if extension == ".docx":
        document = WordDocument(full_path)
        return "\n".join(paragraph.text for paragraph in document.paragraphs)

    if extension in {".txt", ".md", ".csv"}:
        with open(full_path, "r", encoding="utf-8", errors="replace") as input_file:
            return input_file.read()

    return ""


def delete_document_file(stored_name: str) -> None:
    full_path = os.path.join(settings.document_storage, stored_name)
    os.remove(full_path)
