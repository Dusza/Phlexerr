# Security Policy

## Reporting a vulnerability

Please **do not open a public issue** for security problems.

Report them privately through GitHub:
**Security tab → Report a vulnerability** on this repository
(<https://github.com/Dusza/Phlexerr/security/advisories/new>).

Include what you found, how to reproduce it, and the version or image tag
you tested. You can expect an initial reply within a few days. Confirmed issues
are fixed in the next release and credited in the advisory unless you prefer
otherwise.

## Supported versions

Only the latest image (`ghcr.io/dusza/phlexerr:latest`) and the current `main`
branch receive fixes.

## Running Phlexerr safely

- **Change the default password** (`YYZ`) on first login, or set `APP_PASSWORD`.
- **Do not expose Phlexerr directly to the internet.** Use a VPN such as
  WireGuard/Tailscale, or a reverse proxy with HTTPS and additional
  authentication.
- Keep `DRY_RUN` enabled until you have checked what it would delete.
- Your `/config` folder holds API keys for Plex, Radarr, Sonarr and others.
  Keep it private and out of backups you share.
- Never paste API keys, `settings.json` or `.env` into issues or pull requests.
