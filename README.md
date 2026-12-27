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
This does not remove copies from backups.