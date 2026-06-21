# Cursor Worker Lane

Cursor worker is disabled for the charter task.

If enabled later, Cursor worker may only implement bounded repo-local tasks and must not:

- decide acceptance criteria;
- merge or publish;
- write live provider changes;
- access or store secrets;
- commit production pricing history.

Codex remains responsible for review, validation, and final reporting.
