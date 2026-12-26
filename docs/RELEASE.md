# Releasing a version

For somebody who releases the program. Backing up a server and restoring it: `BACKUP.md`.

**The code is public, the values are private, the secrets are encrypted.** Nothing that is a password or a key goes into any git repository in the clear, not
even a private one.

## What a release is

- a tag `vX.Y.Z` in the public repository;
- a **GitHub Release** with four files: `TryHackX-Media-Server-X.Y.Z-windows.zip` (what a user unpacks and starts with `Install.cmd`),
  `TryHackX-Media-Server-X.Y.Z-debian.tar.gz` (the same for Debian: `sudo bash zainstaluj-debian.sh`) and their checksums (`….sha256`);
- a chapter of the release in `CHANGELOG.md`.

The Debian package carries the built page, so the server needs no Node.js. Installing from a clone (`git clone` and `scripts/release-debian.sh --build-frontend`)
stays as the way by hand in `INSTALL-DEBIAN.md`.

## A release step by step

**1. The number of the version: four places, one number.**

```powershell
# pyproject.toml:               version = "X.Y.Z"
# src/media_server/__init__.py: __version__ = "X.Y.Z"
cd frontend
npm version X.Y.Z --no-git-tag-version      # package.json and both entries in package-lock.json
cd ..
.venv\Scripts\python.exe -m pytest tests\test_version.py -q
```

`tests/test_version.py` does not let a release through in which these places differ.

**2. `docs/CHANGELOG.md`:** the chapter “Unreleased” gets the number and the date: a dozen lines or so about what a user will notice and has to do when updating.
The same text is the description of the release (`--notes-file`).

**3. The gate, with the audit of dependencies:**

```powershell
.venv\Scripts\python.exe scripts\check.py --audit
```

**4. Commit and push**, then a **green CI** on that commit. What is released is a commit CI has seen, and not the state of a working folder.

**5. A clean clone and a build of the page.** This step must not be shortened:

```powershell
git clone https://github.com/<account>/media-server.git C:\release\media-server
cd C:\release\media-server
git checkout <the commit from step 4>
cd frontend
npm ci
npm run build
cd ..
```

**Why not from the working folder.** The build takes everything that lies in `frontend/vendor/`: a licensed copy of Font Awesome Pro, packs of presets and shaders
under non-commercial licences, logos of your own. On your own server that is fine; in a public package it would break the licences. And since git ignores
`public/assets/build`, no scan of the repository would see it. In a clean clone there is no `frontend/vendor/`, so the build holds only what is in the repository.
`package-release.py` watches over it too: it **refuses** when `frontend/vendor/` is not empty, or when the build has Pro fonts (`assets/iconpacks/`).

**6. The packages:**

```powershell
python scripts\package-release.py --platform all --list   # what goes in (+), what stays out (-) and why, for both systems
python scripts\package-release.py --platform all          # dist\…-windows.zip and dist\…-debian.tar.gz, each with .sha256
```

Without `--platform` only the Windows package is made; `--platform debian` makes only the Debian one. Both are checked whole (required files, secrets) before the
first one is made.

The script needs only the standard library, so in a clean clone the system's Python is enough. A package can be repeated: the same commit and the same build of the
page give the same file and the same checksum, whatever git's settings (entries are sorted and carry the date of the commit; Windows scripts have CRLF line ends and
every other text file LF, and in the Debian package `.sh` scripts are executable and everything belongs to root).

**7. Check the package: from the unpacked ZIP, not from the clone.**

```powershell
Expand-Archive dist\TryHackX-Media-Server-X.Y.Z-windows.zip C:\release\trial
cd C:\release\trial\TryHackX-Media-Server-X.Y.Z
.\Install.cmd -Preview -ScreenshotDir C:\release\pictures       # every page of the wizard as PNG
.\Install.cmd -DryRun                                           # the whole way without any change
certutil -hashfile ..\..\media-server\dist\TryHackX-Media-Server-X.Y.Z-windows.zip SHA256
```

Before a larger release: a full installation with the wizard on a clean machine, or a virtual one, with WampServer. It is the only test that goes through UAC,
downloads of dependencies and a real restart of Apache.

The Debian package: on a machine with Debian 13, a virtual one will do, also from the unpacked archive:

```bash
sha256sum -c TryHackX-Media-Server-X.Y.Z-debian.tar.gz.sha256
tar xzf TryHackX-Media-Server-X.Y.Z-debian.tar.gz && cd TryHackX-Media-Server-X.Y.Z
bash zainstaluj-debian.sh --dry-run --answers installer/debian/examples/answers-standalone.toml   # changes nothing, no root
sudo bash zainstaluj-debian.sh                                                                     # a full installation
```

This package does not run on Windows; `tests/test_debian_runs.py` does what can be checked without Debian (the generators, and dry runs on stand-ins for the
system's commands).

**8. The tag and the release:** in the clone from step 5 (`C:\release\media-server`), not in the folder of the unpacked package from step 7, which has no `.git`:

```powershell
cd C:\release\media-server
git tag -a vX.Y.Z -m "TryHackX Media Server X.Y.Z"
git push origin vX.Y.Z
gh release create vX.Y.Z `
    dist\TryHackX-Media-Server-X.Y.Z-windows.zip `
    dist\TryHackX-Media-Server-X.Y.Z-windows.zip.sha256 `
    dist\TryHackX-Media-Server-X.Y.Z-debian.tar.gz `
    dist\TryHackX-Media-Server-X.Y.Z-debian.tar.gz.sha256 `
    --title "TryHackX Media Server X.Y.Z" --notes-file release-notes.md
```

Without `gh`: the page of the repository → Releases → “Draft a new release”, choose the tag, drag in all four files. It is worth giving the SHA-256 sums as text in
the notes too.

**9. After the release:** download the ZIP from the release page to another machine, compare the sum (`certutil -hashfile … SHA256`), delete `C:\release`.

**A checksum is not a signature.** The `.sha256` file lies beside the archive, so whoever replaces the archive on the release page replaces the sum too. It protects
against damage, not against a swap. When releases go to strangers: a signed tag (`git tag -s`, with a GPG or SSH key added to the GitHub account; the page of the tag
then says “Verified”) and a signature of the sum itself, for example `ssh-keygen -Y sign -n file -f ~/.ssh/release-key …sha256` or `minisign -S -m …sha256`, with the
public key in the README. Without that, give the sum in the release notes too (step 8): replacing both places at once is harder.

### What goes into a package

What git would show (`git ls-files --cached --others --exclude-standard`), **plus** the built page (`public/assets/build`), **minus**:

| Left out | Why |
|---|---|
| `frontend/` | the sources of the page; the package has it built |
| `tests/`, `installer/tests/`, `.github/` | tests and CI |
| `docs/RELEASE.md` | this description, for somebody who releases the program |
| `scripts/check.py`, `scripts/lock-deps.py`, `scripts/package-release.py`, `requirements-dev.*`, `requirements-build.txt`, `.editorconfig`, `.gitattributes`, `.gitignore` | a programmer's tools |
| `scripts/*-debian.sh`, `deploy/systemd/`, `deploy/fail2ban/`, `zainstaluj-debian.sh`, `installer/debian/` | belong to Debian and are only in the `-debian.tar.gz` package |
| `Zainstaluj.cmd`, `Install.cmd`, `installer/Setup.ps1`, `installer/lib/`, `installer/lang/`, `installer/examples/`, `scripts/*-windows.ps1`, `scripts/*-windows.bat`, the example for WAMP | belong to Windows and are only in the `-windows.zip` package |

The shared parts (the server itself, the helper of both installers in `installer/helper.py` and `installer/setup_helper/`, and the templates of the VPS bundle in
`installer/templates/vps/`) are in both packages: the same commit gives the same server on both systems.

The private configuration, keys, logs, the cache and working notes are ignored by git, so they do not go in. The script checks all the same: it refuses to make a
package when a chosen file looks like a secret by its name (`*.local.toml`, `*.pem`, `*.key`…) or by its content (the same patterns as the `secrets` step of the
gate), or holds a value copied from this machine's `config/config.local.toml`. **In the clean clone from step 5 that file does not exist**, so there is nothing to
compare values with and only the patterns work. That is why step 3 (the gate with `secrets`) runs in the working folder, where the private configuration is, before
the commit.
