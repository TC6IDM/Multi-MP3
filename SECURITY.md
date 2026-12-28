# Security

**Found a way to get at someone's files, passwords or computer through Multi-MP3?** Please don't open a public issue. Use [**Report a vulnerability**](https://github.com/TC6IDM/Multi-MP3/security/advisories/new) on the Security tab: only the maintainer sees it.

Say what you did, what happened, and which version (`git log -1`). This is one person's spare-time project, so an answer can take a few days. Only the newest version on `main` gets fixes.

## What to expect of the web page

It is made for one household on its own network, not for the open internet.

- It only answers this computer unless you open it up (`WEB_BIND`, or uvicorn's `--host`). Set `WEB_USERNAME` and `WEB_PASSWORD` before you do.
- The login goes over plain HTTP. For use from outside, put it behind a VPN, or a proxy with HTTPS.
- Whoever can open the page can start and stop runs, change your links, reset playlists and fetch every song.

Known holes in the packages it uses are looked up every week (`.github/workflows/audit.yml`), and Dependabot proposes their updates.
