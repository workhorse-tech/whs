# Give someone access to private skills

A source is a GitHub repository that publishes skills. The first release of
`whs` uses GitHub repository access. Anyone with read access can read the
whole repository, including its history. Use a separate repository if a
customer should see only some skills.

## Before the first install

1. Ask for the person's GitHub username. Check that you have the right account.
2. In the organisation's repository settings, grant that account **Read**
   directly or through a team. The person must accept the invitation.
   They do not need permission to write or publish releases.
3. Ask the organisation owner to check the Workhorse Skills GitHub App.
   Its installation must include this repository. It needs read access
   to contents, metadata and attestations. Both the person and the app
   must have access for browser sign-in to work.
4. Confirm that the repository has an immutable, published skills release.
   Send the person the [installation guide](README.md), the repository's
   owner and name, the release author's GitHub username and the skill name.
   Never send a shared password or token.

## Check access

Ask the person to run this after signing in. Replace `team` if they chose
a different local name for the repository.

```bash
whs whoami --source team --online
```

Check that the GitHub username is correct and the result says `allowed`.

* `signin_required` means the person needs to sign in. If the source was
  saved as pending, continue with the sign-in step in the guide.
* `access_denied` means GitHub refused the request. Check the account,
  invitation, app installation and any required organisation sign-on.
  Ask the person to open the private repository in the same GitHub account.
  GitHub can hide a private repository from people who cannot read it.

## Remove access

1. Remove the person's direct grant in GitHub. Check team memberships
   and the organisation's base permissions for other ways they can still
   read the repository. Verify that they no longer have access.
2. Ask the person to sign out on each device before removing `whs`.
   Signing out clears the saved sign-in and access decisions for that
   source on that device. It cannot revoke repository access in GitHub.
3. Follow your organisation's process for removing local copies.
   Revocation does not erase installed skills, downloads or repository
   copies. A device that stays offline may restore a cached skill for up
   to seven days after its last successful online access check.

See GitHub's instructions for [managing repository access](https://docs.github.com/en/organizations/managing-user-access-to-your-organizations-repositories/managing-repository-roles/managing-an-individuals-access-to-an-organization-repository)
and [GitHub App user permissions](https://docs.github.com/en/apps/creating-github-apps/authenticating-with-a-github-app/generating-a-user-access-token-for-a-github-app).
