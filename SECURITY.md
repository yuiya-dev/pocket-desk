# Security

Pocket Desk gives full mouse and keyboard control of a PC, so security reports are very welcome.

## Reporting a problem

Please **don't** open a public issue for a security problem. Use GitHub's private reporting
instead: the repository's **Security** tab → **Report a vulnerability**. Include what you
found, how to reproduce it, and what an attacker could do with it.

## What Pocket Desk relies on

- It's meant to be reached only through [Tailscale](https://tailscale.com): by default it
  listens on `127.0.0.1` and the PC's Tailscale address only, and traffic is plain HTTP
  inside Tailscale's encrypted tunnel. Exposing it on a LAN or the internet is unsupported.
- Access needs the password set on the PC (stored as a PBKDF2-SHA256 hash). Logins are
  HMAC-signed cookies; 5 wrong passwords from one address lock it out for 5 minutes.
- The password can only be set or changed from a browser on the PC itself.
- A logged-in phone or laptop sees the screen, controls the PC, and shares its clipboard: text
  copied on the PC is sent to connected devices (never logged). Text the copying app marks
  private, as password managers do, isn't sent.
- Sound: the PC's sound is recorded only while a logged-in device has turned sound on, is sent
  only to those devices, and is never saved.
- Files: a logged-in device can download only the files (or the picture) currently copied on
  the PC (through an unguessable link that stops working once something else is copied, after
  at most 30 minutes' grace), and can save files only into the PC's Downloads folder (or a temp folder, for a paste), never
  over an existing file. Downloads are served as attachments in a sandbox, so a downloaded web
  page can't run as part of Pocket Desk. File names aren't logged.

Issues in those areas, or anything that lets someone control the PC without the password,
are the most important to report.
