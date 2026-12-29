# Linux administrator authentication

The portal authenticates host Linux credentials using the `orvia` PAM service (`common-auth` and `common-account` on Ubuntu). It checks the actual sudo policy for `/usr/bin/python3 -I /opt/h200-console/app/session_worker.py`. Root, locked accounts and non-login shells are rejected. Container accounts do not grant host access.

After eight failed attempts within 15 minutes, for one account name or from one client address, further ones are refused without checking the password until the first of the eight is 15 minutes old. Through an SSH tunnel or a reverse proxy, all administrators share one address.

Every refused name or password gets the same answer. Once a password was checked, its refusal comes no sooner than two seconds later; the broker waits in place of PAM, whose own delay is not used. With Ubuntu's standard PAM and sudo settings, neither the words nor the time tell whether the account exists, the password was wrong or only the sudo right is missing.

The broker launches sudo as the authenticated host UID and supplementary groups. Sudo authenticates and opens a privileged, bounded management worker with the genuine SUDO_USER/SUDO_UID. Restricted sudo accounts that cannot run this management worker cannot log in. No additional sudoers rule or NOPASSWD grant is installed. Passwords are neither written to the application database nor retained after authentication.

Sessions expire after 30 minutes and logout closes their worker. Account validity and sudo policy are checked on each request. Previously accepted background jobs finish before the worker exits; a global file lock serializes management operations across sessions. Worker process restart invalidates sessions. Linux sudo logs record the worker invocation, and the portal's audit JSON plus the system journal record the actor, action, target and result. This is privileged execution through that user's sudo authority, not an unprivileged shell or arbitrary terminal.

The web service retains NoNewPrivileges=yes. The root broker needs NoNewPrivileges=no so its child can drop to the authenticated UID and then actually invoke sudo. The worker source and application directory must be root-owned and not writable by unprivileged accounts. The passwords must cross the network encrypted: turn on [HTTPS](HTTPS.md) or use an SSH tunnel.

Use `sudo passwd USER` and the host sudoers policy to manage access. There is no separate administrator password for the portal. On an upgrade, back up web.json, apply the PAM service and broker drop-in, remove username/password_hash from web.json, and restart only the two dashboard services. Research containers are not restarted.
