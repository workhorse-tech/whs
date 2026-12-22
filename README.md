# Workhorse Skills

`whs` installs skills from GitHub and checks which versions you have.
A skill is a folder of instructions and supporting files for an app.
You choose the repository, the skill and the app that can use it.

Use macOS or Linux on arm64 or x86_64. Windows is unsupported.
You need a terminal, `curl`, `tar` with `gzip`, OpenSSH 8.1 or newer,
and either `sha256sum` or `shasum`. You can install without the GitHub CLI.

## Check and install whs

```bash
curl -fsSL https://github.com/workhorse-tech/whs/releases/latest/download/install.sh | sh
```

The installer uses its pinned signing key to verify the signed checksums and checks the program against them.

To open GitHub yourself, use this form of the installer.

```bash
export WHS_NO_BROWSER=1
curl -fsSL https://github.com/workhorse-tech/whs/releases/latest/download/install.sh | sh
```

1. If the installer finds a supported app, it offers the optional `whs` skill. It tells your apps how to use the command.
2. Only zsh and Bash users see the proposed startup lines. Press Enter to accept them.
   For fish, follow the PATH instruction in the summary if one appears.
3. The installer runs `whs install` for you.
   If you are not signed in, `whs` asks you to sign in.
   Press Enter to open GitHub when prompted. Over SSH, open the address shown without pressing Enter.
   If the browser does not open, use the same address.
   Enter the code from your own terminal and approve Workhorse Skills.
4. Check the apps and paths. With several skills, enter `y` for all, `c` to choose by number or `n` for none.
   After `c`, separate the numbers with spaces. Review the plan for your choice and enter `y` to confirm.
5. Follow the PATH instructions in the summary. Start a new session in your app to use the skills.

For a separate sign-in, pass `--no-browser` to the `login` command.
The installer skips the skills step with `--no-skills`, with `--quiet` or without a terminal.
For unattended installation, pass `--skills` to install all available skills with an existing credential.
The installer then returns the exit code from the skills step.

To update `whs` later, run `whs update`. It needs version 0.4.0 or later: see [Update the program](#update-the-program).
With an earlier version, or if `whs` cannot start, run the installer command above again.

### Check the installer before you run it

1. Open [Releases](https://github.com/workhorse-tech/whs/releases).
   Choose a stable release with a version tag starting with `v`.
   Use the number without the `v` in place of `0.4.2` below.
   If there is no signed version yet, wait for one.
2. Open a new empty folder in your terminal. Save
   [the public signing key](keys/whs-release-signing.pub) there as
   `whs-release-signing.pub`. Display the key.

```bash
cat whs-release-signing.pub
```

Check that you see one line. Compare its first two fields with the key on
the [Workhorse profile](https://github.com/workhorse-tech).
Both must show `ssh-ed25519` followed by the same long string.
Ignore the comment after that string. Stop if a key is missing or differs.

3. Run this block in Bash. It downloads the installer and the signed list
   of checksums. It checks the signature and the installer file before it
   runs the installer. If a check fails, stop and report the fault.

```bash
(
  set -eu
  version=0.4.2
  base="https://github.com/workhorse-tech/whs/releases/download/v$version"
  sums="whs-$version-SHA256SUMS"
  for file in install.sh "$sums" "$sums.sig"; do
    curl -q -fsSL --proto '=https' --proto-redir '=https' -o "$file" "$base/$file"
  done
  printf 'whs-release namespaces="whs-release" %s\n' "$(cat whs-release-signing.pub)" > allowed_signers
  ssh-keygen -Y verify -f allowed_signers -I whs-release -n whs-release -s "$sums.sig" < "$sums"
  grep '  install\.sh$' "$sums" > installer.sha256
  if command -v sha256sum >/dev/null; then
    sha256sum -c installer.sha256
  else
    shasum -a 256 -c installer.sha256
  fi
  sh install.sh --version "$version"
)
```

Look for `Good "whs-release" signature`, `install.sh: OK` and the installer's
confirmation that it verified the signature and SHA-256. The installer asks
about the optional `whs` skill only if it finds a supported app. You can say no.
Keep the uninstall command from the program summary. Do not save your sign-in code.

4. Open a new terminal after accepting the startup lines.
   To use the program in the current Bash or zsh session too, run this command.

```bash
export PATH="$HOME/.local/bin:$PATH"
```

## Install skills later

Workhorse is built in. Sign in when `whs` asks.
`whs` knows the Workhorse skills repository (`workhorse-tech/skills`) and the
GitHub account that publishes its releases. You register nothing first.
Use the GitHub account that accepted the invitation to that repository.

1. If you skipped the skills or received access later, run this command to choose again.

```bash
whs install
```

To install just one skill, give its name.

```bash
whs install org-ontology
```

`whs` lists each supported app that it found and the path for each app.
By default, `whs` installs skills for your user account. Review the scope,
the apps and the paths before you confirm. If `whs` refuses a skill, it explains
why and installs the others. Open a new session in your app to use the skills.
To install for one app only, add `--client` and its value, for example
`--client codex`. Run `whs install --help` to see the values.

2. Check the installed skills and versions.

```bash
whs status
```

3. To update `org-ontology`, review the proposed
   changes and confirm the upgrade.

```bash
whs upgrade org-ontology
```

If an upgrade is available, `whs` shows the installed version and the new version.
If you already have the newest version, `whs` prints that version.
If you installed an exact version with `--version`, `whs status` marks it as pinned.
To allow upgrades, run `whs unpin org-ontology` and then `whs upgrade org-ontology`.
With `--offline`, `whs` compares only cached releases.

Without an interactive terminal, `whs install` does not start the sign-in.
If an app or a script reports `signin_required`, run `whs login` in your
terminal and try again.
To use a skill in one repository only, add `--project PATH` to
`install`, `status`, `upgrade` and `uninstall`.
Use `.` for PATH inside that repository.
For example, run `whs status --project .` in that Git worktree.

## Install from another repository

Ask the person who shared the skill for the repository (`OWNER/REPO`),
the release author's GitHub username (`PUBLISHER`) and the skill name.
Replace those words below. Use the GitHub account that accepted the invitation.
The [access guide](ACCESS.md) explains what the repository owner needs to grant.

1. Give the repository the local name `team`. Check the name and publisher
   before you answer yes.

```bash
whs source add team OWNER/REPO --publisher PUBLISHER
```

For a private repository you may see `signin_required` and
`Saved a pending source`. Continue to sign in. If you see a different
error, check the repository and publisher with the person who shared them.

2. Sign in. Press Enter to open the GitHub page when prompted.
   Over SSH, open the address shown yourself. Enter the code
   from your own terminal and approve Workhorse Skills. Wait for confirmation.

```bash
whs login --source team
```

3. Install the skill. Replace `NAME` with the skill name. The prefix `team/`
   selects this repository.

```bash
whs install team/NAME
```

## Update the program

`whs update` replaces the program. `whs upgrade` advances installed skills. A version before 0.4.0 has no `whs update`: run the installer command again.

Check the installed version and the newest stable release without downloading the program.

```bash
whs update --check
```

To download, verify and test the candidate without replacing anything, run

```bash
whs update --dry-run
```

Review the versions, the installation path and the backup path before you confirm.

```bash
whs update
```

Only the program and receipt change. The shell completions and the `whs` agent skill
stay unchanged. Run the completion command in the result to write the file again.
The installer with `--with-skill` installs the skill for every app it detects.
It backs up each existing copy. With `--force` it also replaces the program.

To go back, replace `OLD` with the previous version number.

```bash
whs update --version OLD
```

If `whs` cannot start, use the printed installer command for the previous version.
Follow [Check and install whs](https://github.com/workhorse-tech/whs#check-and-install-whs)
to check the installer first. Keep the printed `--version`, `--force` and `--dest` arguments.
Leave `whs.previous-OLD` beside the program. Copying it back skips the lock and receipt.

A release below 0.4.0 has no `update` command or update repair.
If a downgrade stops after the rename, check the process before moving the stale lock.
Follow the installer's instructions and reinstall the selected version.

On macOS, an update of `whs` can make macOS ask whether it can use your
saved sign-in. After an update, run `whs whoami --source workhorse --online` in
your terminal. Enter your Mac password and choose Always Allow.
If you gave the source another name, use the name that `whs source list` shows.
Until you do, an app that runs `whs` for you gets `keystore_interaction_required`.

## Report a fault

Run both commands. The second shows the system, kernel release and processor.
Darwin means macOS. Send the version, operating system, failed step
and error code to the person who shared the skill. For a public installer
fault, use [Issues](https://github.com/workhorse-tech/whs/issues).
Keep private names, paths, sign-in codes and credentials out of public reports.

```bash
whs version
uname -srm
```

## Remove whs

Sign out first. Run `whs source list` to see the local name of each source.
Repeat the command for each name. The built-in source has the name `workhorse`
unless you added it under another name.

```bash
whs logout --source workhorse
```

Run the command that starts with `rm -i` in the installer summary.
For the default folder, use this command.

```bash
rm -i "$HOME/.local/bin/whs" "$HOME/.local/bin/.whs-receipt"
```

Check each path before you type `y` and press Enter.
Remove the lines from `# >>> whs >>>` through `# <<< whs <<<` in each startup file
the summary names. Keep the other lines.
Removing these files leaves installed skills, shell completions, backups
and project lock files in place. Review the paths in the summary before
removing any of them. Signing out does not remove your GitHub access.

Your settings, cached downloads and installation records also remain.
On macOS they live in `~/Library/Application Support/whs`. On Linux they
live in `~/.local/state/whs`, or `$XDG_STATE_HOME/whs` if you set an absolute
state path. An explicit `WHS_STATE_DIR` takes precedence on either system.
Keep this folder if you plan to manage the installed skills again.
