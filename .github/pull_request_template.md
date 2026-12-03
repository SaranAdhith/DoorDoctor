## What and why

<!-- One or two sentences. Link the phase or stage in docs/build-log if there is one. -->

## How it was checked

- [ ] `scripts/pre-pr.sh` passes locally (lint, backend tests, typecheck, frontend tests, build)
- [ ] New behaviour has tests; a bug fix has a test that failed before it
- [ ] Checked in the browser if the UI changed (375 / 768 / 1024 / 1440)

## Safety checklist

- [ ] No secrets, keys, or real patient data in the diff, tests or docs
- [ ] Anything patient-scoped is covered by authorization (404 for someone else's) and by the privacy export/erase registry
- [ ] Existing endpoints and response shapes unchanged, or the change is called out below
- [ ] New settings have safe defaults and are documented (`.env.example`, `STATE.md`)
- [ ] Anything AI-generated shown to a person has a deterministic fallback

## Notes for the reviewer

<!-- Known gaps, follow-ups, anything you want a second pair of eyes on. -->
