# Security policy

## Reporting a vulnerability

Please report security problems privately through GitHub: open the repository's **Security** tab
and choose **Report a vulnerability**. Don't open a public issue for them.

Include what an attacker could do, the steps to reproduce it, and the Blockwarden version (shown at
the bottom of every page). You should hear back within a week. Once a fix is released, you will be
credited in the changelog unless you'd rather not be.

## Supported versions

Only the latest release gets security fixes.

## Scope

Of most interest:

- anything that lets someone without an account do something in the panel
- anything that lets a panel user reach beyond the one Minecraft server: other containers, host
  files, the Docker API, or commands the helper should refuse
- a way for a lower role to act as a higher one

[docs/security.md](docs/security.md) describes the security model, including what is out of scope
by design (for example, an admin can already run any Minecraft command).
