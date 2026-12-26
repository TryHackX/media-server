# Security

## Reporting a hole

Do not open a public issue. On GitHub choose **Security → Report a vulnerability**; when that form is not available, write to
**contact@tryhackx.org** with "Security" in the subject. Say which version it is, how to repeat it and what it gives an attacker.
Leave out passwords, keys, private paths and working links to files.

Only the newest release gets fixes.

## What protects the server

**Access to files**

- The transfer service listens on this computer only. Apache gives it one route, and its state and job routes stay closed to
  everybody.
- A browser names an item by its number. The bridge checks the rights and issues a ticket: encrypted and signed (AES-256-GCM), valid
  for minutes, or for hours when it is a film, and good for one purpose only.
- Python resolves the path again and refuses anything outside the media folder, also through a link. The scanner does not follow
  links at all.
- Media folders are only ever read, and must not lie inside a folder Apache serves.

**Accounts**

- Passwords are hashed by PHP. Signing in over plain HTTP is refused, unless the owner allows it for a home network.
- Attempts are limited per address, account and device. Frequent requests meet a challenge, then a pause, then a block
  ([architecture](docs/ARCHITECTURE.md), "Konta i ochrona").
- Two-factor sign-in is available to everybody and can be made obligatory for administrators. Changes that give lasting access ask for
  the password again.
- What an account may do comes from its group. Media folders cannot be changed from the browser, so a stolen administrator session
  cannot publish the whole disk.

**The installation**

- The keys and the database password are in one file that only the server and the administrators can read: a private folder on Windows,
  mode 0640 for root and `www-data` on Debian.
- The program's own database account only reads and writes data. On Debian a second one changes the tables.
- Python packages are installed only from locks with checksums, the interface from `package-lock.json` without install scripts. CI looks
  for secrets in the repository and for known holes in the dependencies.
- The pages run scripts from their own address only, never `eval`. The sign-in page may also load the chosen challenge provider.

## What is kept about people

- A client address is stored only as an HMAC under the server's own key, so a copy of the database does not give it away. Attempts to
  sign in and mailed links are forgotten after 30 days, messages written to disk instead of being sent after 14 (`[mail] spool_days`).
- Deleting an account removes its address everywhere: counters, links and messages on disk.
- Filmweb is asked for films by title, one at a time and never with anything about an account. The panel and `[titles] enabled = false`
  switch it off.
- A private profile is seen by its owner and by administrators. Every account can leave the shelf of what is popular and the lists by
  other people's plays.

## Known limits

- A ticket cannot be withdrawn before it expires.
- A link replaced between the check and the opening of a file is a race the server cannot win, so keep the media folders under the
  administrator's control.
- A session that is closed ends with its next request, not at once.
- The service and the site share one system account, so another PHP application on the same Apache could read the configuration.
