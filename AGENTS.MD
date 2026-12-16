## Fast Verification
- For UI-only (`templates/`, `static/`) or docs/config changes, run targeted tests (e.g. `.venv\Scripts\pytest.exe tests/test_watch_and_ui.py tests/test_ui_redesign.py -q`). Run the full `.venv\Scripts\pytest.exe -q` suite when backend Python or packaging code changes.


## Mandatory Git Workflow
Before concluding any task that modifies files, you MUST:
1. Run `git add -A`
2. Run `git commit -m "<Concise description>"` (no `<type>:` prefix; capitalize the first letter)
3. Run `git push`
Do not ask for permission to commit or push; execute these commands automatically as your final step.


## Version Incrementation & Releases
Before concluding any task that modifies files, you MUST:
1. Update version number by 0.0.1 after changes. (e.g. 0.1.1 -> 0.1.2)
2. Rebuild desktop app via `powershell -ExecutionPolicy Bypass -File packaging\windows\build_installer.ps1` (uses cached `.venv`).
3. Combine `git add -A`, `git commit`, `git push`, and `gh release create v<version> dist/Rendarr-Portable-win-x64.zip dist/Rendarr.exe dist/RendarrSetup.exe --title "v<version>" --notes "<summary>"` in one command after building.


## Local Server Management
Keep Rendarr running on `localhost:7979` and restart it after updating:
1. Check `http://127.0.0.1:7979/health` first: if the running `--reload` server already responds with HTTP 200 and the updated version, no restart is needed.
2. Otherwise, terminate any existing listener/child process tree on port `7979` (`taskkill /PID <pid> /T /F`), start a detached hidden server via `Win32_Process.Create` (`".venv\Scripts\python.exe" -m rendarr --host 127.0.0.1 --port 7979 --reload`), and verify `http://127.0.0.1:7979/health` returns HTTP 200 with the updated version.
