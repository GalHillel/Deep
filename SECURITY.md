# Security

## Reporting a problem

Please do not describe a vulnerability in a public issue. Open an issue that only
asks for a private contact, and you will get one. Fixes are made for the latest
release.

## What Deep protects against

| Threat | Protection |
|---|---|
| Damaged or altered objects | Every object is compared with its SHA-1 ID when it is read and received. SHA-1 finds damage, but is weak against an attacker who prepares collisions; Deep has no collision detection. |
| A malicious repository writing outside the project | Paths such as `../x`, `.git/config`, `C:\x` or `aux.txt` are rejected before anything is written. Files are never written through symbolic links. |
| Cloned repositories running code | Hooks, plugins and configuration are not part of a repository and are never transferred. |
| Tokens leaking | A token is sent to its own host only, never over plain HTTP (except to this computer) and not across redirects to another host. |
| Decompression bombs | Objects over 1 GiB are refused (`DEEP_MAX_OBJECT_SIZE`). |
| Other web sites using Deep Studio | Studio listens on 127.0.0.1 and checks `Host` and `Origin`. |

## What it does not protect against

- **Pipelines, hooks, plugins and `deep sandbox` run with your rights.**
  `sandbox` provides a clean environment and a time limit. It is not isolation.
  Do not run code you do not trust.
- **Other programs on your computer.** Anything running as you can use Studio and
  change `.deep`. Studio has no login.
- **The daemon's traffic is not encrypted.** Tokens and contents can be read on the
  way. Use it on a trusted network or through an SSH tunnel. Everyone who can
  connect can read; only users with a role that allows it can push. A push starts
  the repository's pipeline on the server.
- **Commit signatures are HMACs with a shared key.** They show that nobody without
  the key changed a commit. Everyone who can verify can also sign, so they do not
  prove who wrote it.
- **The audit log has no secret.** Its hash chain reveals accidental or partial
  changes. Someone who can write the file can rebuild the chain.
- **`deep ai review` finds common secret patterns**, not all of them.

Signing keys are stored in `.deep/keys`. Set `DEEP_KEYRING_PASSPHRASE` to encrypt
them (scrypt, HMAC-SHA256 stream and tag).
