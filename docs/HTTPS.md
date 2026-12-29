# HTTPS

Signing in takes the password of a Linux administrator, so it must not cross the network readable. The dashboard speaks HTTPS itself. It needs no proxy and no further service.

## Turning it on

```sh
sudo python3 /opt/h200-console/app/certificate.py
```

`install.py` does this by itself when it is given an address of the network. After an update from an earlier version, run it once.

The command makes a certificate for the names in `H200_TRUSTED_HOSTS`, starts the web service again, and checks that it answers. Only the pages are gone for a moment: the control broker, admin work and all containers run on. At the end it prints the new address and what to do on the PCs. Everybody signs in again there.

Then change the Linux passwords that were used for signing in before. They have crossed the network readable.

## On every PC, once

No public authority vouches for the private address of a server. So the server has an authority of its own, and every PC has to be told to trust it. The authority can vouch for this dashboard only: browsers refuse a certificate of it for any other name.

On Windows, for Chrome and Edge:

```powershell
scp <account>@<server>:/opt/h200-console/gpu-server-ca.crt .
certutil -user -addstore Root gpu-server-ca.crt
```

Windows asks before it adds the authority and shows its number. Agree only if it is the number that the server printed. To see it again on the server:

```sh
openssl x509 -in /opt/h200-console/gpu-server-ca.crt -noout -fingerprint -sha1
```

On other systems, and in browsers with a list of their own, add the same file as an authority for web sites.

A PC that was not told shows a security warning. Do not go on past it and do not enter a password there: the warning is the only sign if somebody else answers in place of the server.

## What the old address shows

Plain HTTP from the network gets a page with the new address and nothing else. It has no field for a password, and one that is sent there all the same is not looked at. A page that was still open says that the sign-in has ended and leads there. It has ended for good, also for somebody who heard its cookie on the way.

Change the bookmarks. To a browser the two addresses are two sites, so whoever comes over the old one has to sign in again.

On the server itself, `http://127.0.0.1:18600` stays as it was: for an SSH tunnel (`Open-Console.ps1`), for a proxy on the server and for the check after an update. `/healthz` answers in plain HTTP everywhere.

An installation from before HTTPS may listen at the address of the network only. There the server itself gets the page with the new address too. If a tunnel or a proxy on the server needs the dashboard, add `--bind 127.0.0.1:18600` to `ExecStart` and start the service again:

```sh
sudo systemctl edit --full h200-console-web.service
sudo systemctl restart h200-console-web.service
```

## Renewal

A certificate lasts 397 days. The broker makes the next one 60 days before the end, and the web service takes it without a restart. The PCs notice nothing. The authority lasts ten years.

Run the command again when the address or the name of the server changes. The authority cannot vouch for a new name, so there will be a new authority, and every PC has to be told again. The command says so. At any other time it only renews the certificate.

If the browsers say that the certificate has ended, run the command too. `sudo journalctl -u h200-console-broker.service` says why the broker did not renew it.

| File | |
| --- | --- |
| `/etc/h200-console/https/server.pem` | Certificate and key of the web service |
| `/etc/h200-console/https/ca.key` | Key of the authority. Only root reads it. |
| `/opt/h200-console/gpu-server-ca.crt` | The authority for the PCs, without its key |

## A certificate from somebody else

A server with a name of its own can have a certificate from an authority that every PC knows already. Put the certificate, those between it and its authority, and the key into one file, in this order, and start the web service again:

```sh
sudo install -d -o root -g h200-console -m 750 /etc/h200-console/https
sudo install -o root -g h200-console -m 640 <the file> /etc/h200-console/https/server.pem
sudo systemctl restart h200-console-web.service
```

The dashboard does not renew it. Put a new file there in time, with the second line. It counts from the next visitor on. If it cannot be used, the one before stays and `sudo journalctl -u h200-console-web.service` says why, so look in the browser whether the new one is there. Had the server an authority of its own before, move its folder away first (below).

## The way back to plain HTTP

```sh
sudo mv -T /etc/h200-console/https /etc/h200-console/https.off
sudo systemctl restart h200-console-web.service
```

The dashboard answers at the `http://` address again, and passwords cross the network readable again. Move the folder back the same way and restart the service to return to HTTPS. The authority is the same then, so the PCs need nothing.

Tell everybody to use the `http://` address. A browser that still asks for `https://` waits for half a minute, and four of them at the same time hold up the dashboard for everybody else.

The web service never goes back by itself. If it cannot read its certificate, it does not start, and `sudo journalctl -u h200-console-web.service` says why.
