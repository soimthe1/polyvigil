# Security policy

## Reporting a vulnerability

Please **do not open a public issue** for a security problem. Report it privately through GitHub:
**Security** tab → **Report a vulnerability** on this repository. Include what you found, how to reproduce it, the
version or commit, and the impact you expect.

You will get an acknowledgement within a few working days, and we will keep you updated while a fix is prepared.
Please give us a reasonable time to release the fix before disclosing details publicly; you will be credited unless
you prefer not to be.

## Supported versions

Security fixes go into the latest release and the `main` branch. Run the latest release.

## How PolyVigil is built to stay safe

- **Read-only** on every monitored database: monitoring logins need only view / monitor rights, and fix scripts are
  shown for a person to review, never run by PolyVigil.
- **Secrets** live only in environment variables or `*_FILE` secrets, never in configuration files (the loader
  refuses them); credentials typed in the console are encrypted at rest and never returned to the browser.
- **Optional sign-in** against your directory (LDAP / Active Directory) with roles and an audit log of every sign-in
  and change; sessions are signed, HttpOnly, SameSite=Strict cookies.
- **No data leaves your network**: no telemetry, no cloud calls; the AI is your own model server or none.
- **Every push** is checked for private paths, addresses and secrets by `scripts/release_check.py` and the pre-push
  hook.

Details: [docs/REFERENCE.md](docs/REFERENCE.md#security).
