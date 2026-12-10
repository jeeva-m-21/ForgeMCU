## What and why

## How it was verified
- [ ] `pytest -q` passes
- [ ] `ruff check forgemcu tests` passes
- [ ] Frontend: `npx tsc --noEmit && npm run build` (if UI changed)
- [ ] Eval numbers attached if prompts, agents or the pipeline changed (`forgemcu eval ...`)
