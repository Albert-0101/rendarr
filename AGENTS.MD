## Mandatory Git Workflow
Before concluding any task that modifies files, you MUST:
1. Run `git add -A`
2. Run `git commit -m "<Concise description>"` (no `<type>:` prefix; capitalize the first letter)
3. Run `git push`
Do not ask for permission to commit or push; execute these commands automatically as your final step.


## Version Incrementation & Releases
Before concluding any task that modifies files, you MUST:
1. Update version number by 0.0.1 after changes. (e.g. 0.1.1 -> 0.1.2)
2. Rebuild desktop app.
3. After pushing to GitHub, create a new GitHub release for the new version tag (e.g. `v0.2.2`) including `dist/Rendarr-Portable-win-x64.zip`, `dist/Rendarr.exe`, and `dist/RendarrSetup.exe`.


## Local Server Management
Keep Rendarr running on `localhost:7979` and restart it after updating:
1. Before concluding any task that modifies files (after rebuilding/updating), stop any running local Rendarr server process on port `7979` and start a detached background instance using `.venv\Scripts\python.exe -m rendarr --host 127.0.0.1 --port 7979 --reload`.
2. Verify `http://127.0.0.1:7979/health` responds with HTTP 200 and the updated version.
