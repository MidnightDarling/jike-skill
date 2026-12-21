# Security Policy

## Reporting Vulnerabilities

Please report security issues through GitHub Security Advisories for this
repository:

https://github.com/MidnightDarling/jike-skill/security/advisories/new

Do not post Jike tokens, QR payloads, exported private histories, or proof of
exploitation in public issues.

## Token Handling

Jike refresh tokens are long-lived credentials. Prefer `--token-file` /
`JIKE_TOKEN_FILE` or environment variables for normal use, and use
`jike auth --out PATH` when writing token JSON to disk so the file is created
atomically with owner-only (`0600`) permissions on POSIX systems. On non-POSIX
systems, restrict the destination directory or file ACL to your user account
before storing tokens.
