# Apply the patch, migrate and test (Windows PowerShell)

This ZIP replaces the earlier CFS ONE patch: it contains the whole set (87 files), not only the corrections, so extract it over the **original** project, or over the earlier patch result (same paths, files simply overwrite).

Run on a COPY or a branch first. Back up the database before migrating production.

```powershell
# 1. Go to your CFS ONE project root (the folder containing backend\ and frontend\)
cd C:\path\to\cfs-one

# 2. Back up, then unzip the patch over the project (same folder structure)
Copy-Item . ..\cfs-one-backup -Recurse
Expand-Archive -Path "$HOME\Downloads\CFS_ONE_IMPLEMENTATION_PATCH.zip" -DestinationPath . -Force

# 3. Backend: activate your venv, check and apply migrations
cd backend
.\venv\Scripts\Activate.ps1          # or your own venv path
python manage.py makemigrations --check --dry-run   # expect: No changes detected
python manage.py migrate             # applies recurring 0007, insurance 0014-0016, performance 0021, sourcing 0001-0002

# 4. Backend tests. Use a TEST/LOCAL Postgres in DATABASE_URL, never the production database
#    (the test run creates and drops a test_* database). Do not run tests with the production .env loaded.
$env:DJANGO_SETTINGS_MODULE = "config.settings.test"
python -m pytest -q        # whole repo: apps AND the root tests folder
#   new-feature suites only:
python -m pytest apps/sourcing apps/insurance apps/recurring apps/performance tests -q

# 5. Frontend
cd ..\frontend
npm install
npx tsc --noEmit
npm test
npm run build
```

Rollback: restore the backup folder and database backup. `python manage.py migrate insurance 0013` / `sourcing zero` / `performance 0020` / `recurring 0006` reverse the new migrations (the new tables are append-only; reverse them only on a copy).

After migrating: the new Insurance KPI plan appears as a **DRAFT** (Admin → KRA configuration). Confirm the flagged placeholder lines, then activate it.
