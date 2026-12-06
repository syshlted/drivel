---
paths:
  - "internal/gauth/**"
  - "cmd/drivel/login*.go"
---

# Google credentials (`internal/gauth`)

*Level 1 brief; `AGENTS.md` has the map. Long form: DESIGN.md §9, M26.*

## Where it lives

- `internal/gauth` — Google OAuth: credentials.json/token.json I/O and the
  interactive login flow (loopback redirect + manual paste, rclone-style).

## M26: credentials in a secret service (deferred)

**M26** credentials in a secret service — an opt-in, per-account alternative to an
OAuth refresh token in a `0600` file: `login` writes it to the desktop secret
service, a mount reads it back. Unscheduled, not started, and **deferred
2026-10-06** pending the master-passphrase question below. **It is secret-at-rest
and not isolation**, and that has to be said in the docs: it keeps the token out
of a dotfile backup, a synced home directory and a pasted config, and it does
*nothing* against another process running as the same user, which can ask the
service exactly as it could have read the file. **There is no per-application
access control and the protocol has no room for one** — no caller identity in any
signature, gnome-keyring had ACLs keyed on `/proc` exe paths and dropped them as
unenforceable between processes of one uid, KWallet's app name is caller-supplied,
and Flatpak's per-app secrets are enforced by the *sandbox* and not the keyring
(M9 rule 8's built-environment-is-not-a-sandbox, in a second place). Seven things
are decided and in DESIGN.md §9/M26. **KWallet 5+ and gnome-keyring are one
backend** (both implement the freedesktop Secret Service D-Bus interface), so
there is no desktop detection to get wrong. **The token is already read-only at
mount**, which is what makes this small: `gauth.SaveToken` has one caller
(`login`), the provider only `LoadToken`s and lets `oauth2` refresh in memory
without writing back, so the feature needs read at mount and write at login — no
write-back across the seam, no protocol change. **The host does the lookup and
`plugin/env.go` must not grow an entry**: D-Bus is deliberately unreachable below
the seam (every `XDG_*` dropped, no `DBUS_SESSION_BUS_ADDRESS`), and admitting it
would be strictly worse than the `SSH_AUTH_SOCK` exception it would cite — an
agent signs with ssh keys, the secret service hands over *everything* the user has
stored, to every backend including an out-of-tree one. **A boot mount cannot reach
it and must refuse, naming the account** — no session bus, no unlocked keyring,
nobody to answer a prompt (M18 rule 6 again) — and **falling back to the file is
the trap, not the kindness**, because then the file still has to exist and the
feature bought nothing while appearing to work. **GPG is declined**: pinentry must
prompt, a daemon has no tty and may have no display, and a passphrase-less key is
a file again. **`godbus/dbus/v5` over `zalando/go-keyring`** — the latter shells
out to `secret-tool`, so the secret transits a child process and an external
binary becomes a requirement; macOS Keychain is deferred because it needs cgo or
`security(1)` and §2.9's pure-Go build is worth more. And **it is the third
consumer of `provider.Params`** — the host cannot know which provider settings are
secret-valued (M8 rule 4 cuts both ways), which is the same declaration M12 needs
for its inner store and the M17–M21 group needs for local-path validation; build
it once.

Two things came out of the 2026-10-06 discussion and are why it is deferred rather
than scheduled. **systemd credentials are the complement for the boot case the
keyring must refuse**, and the only mechanism in play whose granularity is
actually enforced — `LoadCredentialEncrypted=` puts a TPM- or host-sealed secret
in `$CREDENTIALS_DIRECTORY` scoped to one unit, and `gauth.LoadToken` already
takes a path, so the read side is nearly free; it cannot be expressed in an fstab
`-o` line and its interaction with M16's `run-as=` drop is unchecked. And **a
master passphrase in rclone's shape may replace the whole milestone**: it is
backend-neutral (so it answers "only Drive wants a keyring" instead of inheriting
it), needs no session service, and its password-command *is* M18 rule 6's
delegation — which makes the keyring and systemd creds **sources** for it rather
than rivals. The cost is M8 rule 5, so the version that fits drivel encrypts
**secret values, not the config file**, which stays plaintext and commented. The
older first question — whether any of this belongs above the seam, since **SFTP
already solved it differently and correctly** (M18 rule 6: no password, no
passphrase, agent instead) — is downstream of that one now.
