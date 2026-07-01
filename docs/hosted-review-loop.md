# Hosted Review Loop

Ratelette opts in to hosted Mergeguez review only for Speculoos-managed PR branches on `dev`.

The accepted review request form is:

```text
@mergeguez review --sha <exact-head-sha>
```

Operators should use the exact PR head SHA from broker readback, not a short SHA or a moving branch name. The listener rejects unsupported commands, unexpected bases, and branch names outside the Ratelette opt-in pattern.

## Boundary

- Allowed base: `dev`.
- Allowed head pattern: `speculoos/pr-*`.
- Review authority: read PR state and diff, publish review evidence, and optionally publish a review check.
- No authority: push, merge, release, Project mutation, provider calls, or pricing writes.

## Merge Gate

Before strict `user_api` merge, collect:

- local validation evidence;
- hosted Mergeguez review evidence on the exact head SHA;
- broker PR state showing open, clean, expected base, expected head branch, and expected head SHA;
- `merge-plan --dry-run` with actor `user_api`.

The merge approval must name the PR number, base branch, head branch, exact head SHA, and actor.

## Closeout

After merge, close Ratelette metadata with `surface-sync --close-merged-task`, sync local `dev`, verify Plancha idle readback, and delete the merged same-repo PR branch only through the guarded branch cleanup command when PR number, branch, and SHA all match.
