# Releasing

`main` only takes pull requests, merged by rebase once CI passes. Rebasing
makes new commits, so tag what landed on `main`, not the branch.

1. On a branch, add a `debian/changelog` entry (`dch -v X.Y.Z -D unstable`).
   It is the only place the version lives; `pyproject.toml` reads it from
   there.
2. Commit as `Release X.Y.Z`, push the branch, open a PR and rebase-merge it.
3. Tag the merged release commit, which must be the tip of `main`:

   ```
   git switch main && git pull --ff-only
   git log -1    # Release X.Y.Z
   git tag -a vX.Y.Z -m vX.Y.Z && git push origin vX.Y.Z
   ```

The tag makes CI build the `.deb`, publish a GitHub Release and update the
apt repo.
