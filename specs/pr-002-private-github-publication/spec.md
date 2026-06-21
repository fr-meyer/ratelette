# PR-002 Spec - Private GitHub Publication

## Objective

Publish Ratelette to GitHub as a private repository and link private project surfaces.

## Current Blocker

The repository does not exist yet, and the current automation lanes cannot create it:

- container `gh` is unauthenticated;
- the GitHub connector has no repository-create operation;
- Mergeguez has no repo-create command and its user-token lane is not authorized;
- the authorized project-token lane only covers project operations;
- the Mac node `gh` check timed out.

## Acceptance Criteria

- `fr-meyer/ratelette` exists.
- Repository visibility is private.
- Remote `main` and `dev` branches exist.
- GitHub default branch is `main`.
- A private GitHub Project is created or linked.
- `.speculoos/surfaces/github.yaml` contains the remote repo and surface references.

## Out Of Scope

- Public repo creation.
- Open-source licensing.
- Production write code.
- Real pricing or guest data.
