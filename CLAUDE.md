# AI-Learning

The only live project here is Crackle (`Projects/coffeeroaster04/`), a Flask app that Josh uses to log his coffee roasts. The rest is history: `coffeeroaster01` to `03` are finished exercises, and `Notes/` is his journal. Leave both as they are unless he asks.

## Git
- Commit on a branch as pieces are proven, push that branch and open a pull request.
- Josh merges into `main`. That is the version PythonAnywhere pulls.

## Crackle: what to work on
- It is a finished app in maintenance. Fix bugs, tidy loose ends, and refactor when that makes it easier to maintain.
- Ask before adding a feature or changing how data is stored.
- Not planned: logging fan and heat changes by hand (they come in with an Artisan import), roaster-native profile formats, and splitting `app.py` into Blueprints.

## Crackle: check your work
Run these from `Projects/coffeeroaster04/`. All must pass before a merge.
- `uv run pytest`, or `SKIP_BROWSER_TESTS=1 uv run pytest` without the browser check
- `ruff check .`
- `ruff format --check .` (run `ruff format .` freely to fix it)

## Crackle: protect the roasts
- The live roasts, profiles and accounts exist only in gitignored `data/` files on PythonAnywhere. Never recreate, `git checkout` or `git reset` those files.
- If a data file is corrupted, stop and say so. Never replace it with an empty one.
- Before Josh pulls a change that rewrites those files, ask him to download `data/` from PythonAnywhere and check that the copy opens. This applies even where `DEPLOY.md` says an update needs no backup.
- Scripts must not `import app`, because its startup step rewrites live files. Use `data_persistence` and `calculations`, as `calibration_report.py` does.

## Crackle: keep these in step
- `SPEC.md` is the source of truth. Update it in the same change as the behavior, and keep the status in `to-do.md` current.
- For a change users can see, follow "Releasing" in `README.md`, and update `templates/help.html` if a label or step changes.
