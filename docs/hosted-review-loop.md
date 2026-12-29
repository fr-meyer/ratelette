# Pullfrog review for Ratelette

Use the private repository's Pullfrog workflow for changes from a
`speculoos/pr-*` branch into `dev`. Keep live credentials, provider responses,
owner messages and private paths out of the review request. The review
authorizes no deployment, provider operation, release or merge.

## Request a review

1. Confirm the PR is open, ready, from this repository and aimed at `dev`.
   Record both full commit IDs and the changed files. Review workflow changes
   before dispatching anything from a branch.
2. Run the offline tests, compile checks, shell checks, REST boundary and
   whitespace check. Check changed files for private data.
3. With authorization, use the repository's **Pullfrog** workflow on the
   verified PR branch. Include the PR number, full head and base commit IDs
   and a request for a review of the complete diff. Check for an existing
   review or running job first. A PR mention alone may not start the job.

## Verify and merge

Find the review submitted by `pullfrog[bot]` on that exact commit. Confirm
the verdict, file coverage and base. A successful workflow alone can also
mean findings were posted. Resolve every finding, rerun validation and get
a fresh review if the commit pair changes. A missing review, incomplete
coverage or unresolved discussion blocks the merge.

Before a user-authorized merge, read the PR again. Check the repository,
branches, both commit IDs, mergeability, threads, CI matrix and workflow
conclusion. Use the approved user identity and require the reviewed head
SHA in the merge request. Compare the resulting merge parents and source
tree with the reviewed pair. Record the PR, review URL, CI and merge
commit privately. Sync a clean local `dev` without modifying any operator
checkout. Branch cleanup, release and runtime activation are separate
operations.
