# Security

Report vulnerabilities privately through GitHub's security reporting mechanism when enabled; do not include passwords, tokens, live account identifiers, backup archives or private server configuration in issues.

This is an early administrative tool for trusted operators, not a hardened multi-tenant hosting platform. Containers share the host kernel. A requested root-access preset does not imply kernel-level isolation or safe arbitrary privilege escalation.

Controls include a non-root web service, a root-owned Unix socket, CSRF tokens, administrator sessions, bounded resource input, lab/GPU mutation allowlists, constant official-registry URLs, root-approved provisioning, confirmation-gated recreation of eligible managed environments, and a clean-up that removes only what nothing uses. Protected-lab rejection is tested before execution of mutation commands.

Backups are sensitive and remain root-readable. Existing accounts and passwords are not bundled. Do not put real credentials in fixtures or screenshots. Signing in takes the password of a Linux administrator: turn on [HTTPS](docs/HTTPS.md) or use an SSH tunnel, and do not open the listener to the public.
