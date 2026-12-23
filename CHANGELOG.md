# Changelog

## 0.2.0 (2026-12-23)

First public release.

- `kit.py init` sets up a new project. `kit.py adopt` and `activate` move an existing one over after a handover checklist.
- `kit.py check` validates the configuration, `kit.py upgrade` refreshes the rules and keeps your settings.
- Two presets: `solo` (one subscription, you open the worker sessions) and `author` (several providers and accounts, workers started through Orca).
- `pick_account.py` picks an account by weekly quota. It needs Orca.
- Configuration, tracker and handover checklist in English and Chinese.

Known gaps: the `author` preset has not yet been run end to end on a real task, only its scripts were tested. Windows is not supported.
