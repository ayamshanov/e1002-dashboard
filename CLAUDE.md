# CLAUDE.md

Read [AGENTS.md](AGENTS.md): it is the single source of truth for building, testing and deploying this repository.

Quick reminders: run `make test-fast` while working and `make test` before committing; nothing may overflow the 800×480 screen
(`server/tests/test_layout.py`); every UI string goes into the locale files (`server/app/locales/en.json` is the reference and must
contain every key, keep `ru.json` complete); code, comments and docs are English only, with no to-do / fix-me marker comments; never commit
secrets, personal hostnames or the owner's photo-frame collections.
