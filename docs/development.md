# Development

## Frontend Dev Mode

For live frontend development, start the FastAPI backend first:

```bash
uvicorn analytics_app:app --reload
```

Then start the Vite dev server in a second terminal:

```bash
cd frontend
npm run dev
```

The dev server opens the React UI automatically. If it does not, use the local Vite URL shown in the terminal.

Vite proxies `/api`, `/api/chat/ws`, and `/static` requests to the FastAPI backend on `http://127.0.0.1:8000`. The backend needs WebSocket support, so install dependencies from `requirements.txt`, which uses `uvicorn[standard]`.

## API Surface

- `GET /`: frontend
- `GET /api/health`: health check
- `GET /api/sessions`: list sessions
- `POST /api/sessions`: create a session
- `GET /api/sessions/{session_id}`: fetch a session snapshot
- `POST /api/sessions/{session_id}/uploads`: upload a file into the session
- `DELETE /api/sessions/{session_id}/uploads/{upload_index}`: remove an uploaded session file
- `PATCH /api/sessions/{session_id}`: rename or pin a session
- `DELETE /api/sessions/{session_id}`: delete a session
- `POST /api/sessions/{session_id}/stop`: request stop
- `POST /api/sessions/{session_id}/retry-failed-step`: legacy endpoint; returns a conflict while `sentia_agents` is active
- `GET /api/sessions/{session_id}/export`: export chat history
- `POST /api/chat`: synchronous chat request
- `WS /api/chat/ws?session_id=...`: streaming chat updates
- `GET /api/artifacts/{session_id}/{artifact_id}`: download an artifact

## Desktop builds

Run these commands from the repository root after completing the [source setup](../README.md#run-from-source). Electron uses the Python environment in `.venv` for development. A packaged app starts a PyInstaller executable on a free localhost port.

```bash
npm --prefix frontend run desktop
```

To create an installer, activate the same Python environment and install the packaging dependency.

```bash
python -m pip install -r requirements-desktop.txt
npm --prefix frontend run desktop:pack:mac -- --publish never
```

Build on the target platform. On Windows use `desktop:pack:win` instead. For an unpacked build use `desktop:pack`. Output goes to `frontend/release/`. The build copies the complete table directory into the application. Use a clean checkout and review the bundled data before distribution.

### Build privacy

Use a fresh checkout outside your home directory and a Python installation outside your user profile. The macOS preview was built with Homebrew Python 3.11 on Apple silicon. Check the location with `python -c "import sys; print(sys.base_prefix)"`. A virtual environment can still package libraries from its base interpreter. Compiled libraries and cached bytecode can retain absolute paths.

Before uploading, mount the image read-only, verify its signature, inspect the app resources and extracted archives for local identifiers and secrets, and test the packaged backend. Compare the uploaded SHA-256 digest with `shasum -a 256` of the verified DMG. Keep installers in release assets. Automatic publishing and update checks are disabled for this preview.

For macOS distribution use a Developer ID signing identity. The [notarization hook](../frontend/electron/notarize.cjs) expects `APPLE_ID`, `APPLE_APP_SPECIFIC_PASSWORD` and `APPLE_TEAM_ID` in the build environment. Keep credentials out of version control. Verify signing and notarization before sharing a production build.

## Sandbox troubleshooting

Start Docker Desktop and wait until `docker info` succeeds. If the first analysis fails while creating the image, build it from the repository root and retry.

```bash
docker build -f sentia_agents/Dockerfile.sandbox -t sentia-agents-sandbox:latest .
```

## Tests

```bash
python -m pip install pytest
python -m pytest -q
npm --prefix frontend run build
```
