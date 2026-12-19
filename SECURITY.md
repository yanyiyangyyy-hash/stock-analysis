# Security Policy

## Supported Versions

Only the latest release on the `main` branch receives security fixes.

| Version | Supported |
| ------- | --------- |
| Latest (`main`) | Yes |
| Older releases | No |

## Reporting a Vulnerability

Please do **not** open a public issue for security problems.

Use GitHub's private vulnerability reporting instead:
**Security tab → Report a vulnerability** on this repository. If that option
is unavailable, open a regular issue asking the maintainer for a private
channel, without including exploit details.

Please include:

- A description of the issue and its impact
- Steps to reproduce (command, config shape with secrets removed, input data)
- Your Python version and operating system

You can expect an initial response within about a week. This is a small
student-maintained project, so fixes are best-effort; confirmed issues will be
fixed on `main` and credited in the changelog unless you prefer otherwise.

## Scope Notes

- The tool runs locally. The web interface listens only on `127.0.0.1`, and
  automation notifications write only to a local outbox by default.
- Never commit API keys, tokens, or personal holdings. If you find a secret
  in the repository history, report it privately as above.
- Market data comes from public endpoints; data-source outages or format
  changes are bugs, not security issues — please use the bug report template.
