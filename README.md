<!--
# @file      README.md
# @brief     Provides setup and run instructions for AutoPM-AI.
# @author    Dipesh Karmakar <dipesh.karmakar@gmail.com>
# @date      2026-12-27
# @version   1.0.0
# @copyright Copyright (c) 2026 Dipesh Karmakar. All rights reserved.
# @license   GPL3
-->

# AutoPM-AI

## Start the application

```bash
cp .env.example .env
docker compose up --build
```

- Frontend: http://localhost:5173
- Backend: http://localhost:8000
- API documentation: http://localhost:8000/docs

## First development step

The application currently provides:

- Development identity header
- Organization and user setup
- Project creation and listing
- Project membership roles
- Project-level access checks
- Audit event recording

## Documents

Open a project and select **Documents** to upload or search its files. Project members,
managers, and administrators can delete a document using its **Delete** button.
After confirmation, the stored file, metadata, and extracted search text are removed.
This does not remove copies from backups. Search matches an exact word or phrase
(ignoring case) in extracted text; it does not yet answer questions. Image-only PDFs
need OCR, which is not yet available.

## Local document questions

The optional AI service uses Ollama on an NVIDIA GPU. Install the NVIDIA driver
and NVIDIA Container Toolkit before starting it. The following models can be
tested on a 12 GB RTX 3060; actual memory usage depends on the context and other
GPU workloads.

```bash
docker compose --profile ai up -d --build
docker compose exec ollama ollama pull qwen2.5:7b-instruct-q4_K_M
docker compose exec ollama ollama pull qwen2.5:1.5b-instruct-q4_K_M
docker compose exec ollama ollama pull mistral:7b-instruct-v0.3-q4_K_M
```

Ollama is available on the host at http://localhost:11434. The Compose port
mapping also exposes it on other host interfaces; Ollama's API is unauthenticated,
so restrict network access with a firewall if needed.

Open a project and select **Documents** to configure the model below the upload
panel and ask about its files. Questions
and selected passages are sent to the local Ollama container, not a cloud model. The
model selector chooses an installed model for the current question; the choice is
not saved when leaving the page. The default is configured with `OLLAMA_MODEL`.
Questions and answers appear together in a chat-style panel with collapsible source
passages. The chat is temporary and each question is answered independently; previous
messages are not sent as context. Model thought
traces and internet search are not currently available; generated links are not verified.
Project administrators can also browse for a trusted, single-file GGUF model up to
12 GiB and import it. Choose an installed chat-template model from the **same model
family** as the file; a mismatched template may produce unusable answers. Imports
are shared across projects and may temporarily require additional disk space.

Models are stored on the host in `./ollama/models/` by default, not in Git. To use
another host directory, set `OLLAMA_MODELS_DIR` in `.env`, copy any existing models
to that directory, and recreate Ollama with
`docker compose --profile ai up -d ollama`. Changing the path does not move models
automatically. An older installation
may still have a named Docker volume; preserve it until its models are copied and
verified. To stop only the AI service, run `docker compose stop ollama`. The rest of
the app can run without it.

This is an early prototype: passage selection uses keyword matching, not semantic
search, and can miss relevant information. It includes draft documents and labels
their status. AI answers and citations can be wrong; check the displayed passages
before relying on an answer. PDF page references and OCR are not available yet.
Development authentication and document handling are not production-ready.