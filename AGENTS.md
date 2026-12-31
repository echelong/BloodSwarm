# BloodSwarm agent instructions

Repository: https://github.com/echelong/BloodSwarm

## Permanent Git identity policy

Sole authorized commit and push identity: **echelong**
`<186010546+echelong@users.noreply.github.com>`

Every coding agent working in this repository, including Codebuff, Freebuff,
Claude Code, Codex, OpenCode, Cline, Grok, and any future assistant, must:

- Never add AI co-author trailers.
- Never add generated-by signatures or promotional attribution.
- Never commit under an AI, bot, or assistant identity.
- Never push using another GitHub account.
- Never bypass repository identity protections.
- Never disable these safeguards during development.
- Never rewrite published history unless the repository owner explicitly requests it.

Commit messages must contain only the human description of the change. Do not
append `Co-Authored-By`, `Generated with`, `Made with`, session URLs, or tool
signatures.

If a tool offers an attribution setting, disable it for this repository.
Codebuff/Freebuff: `suppressCommitAttribution` exists as an SDK/agent-template
option in the installed Freebuff build; this repository still forbids attribution
even when a tool would otherwise add it. Project `AGENTS.md` instructions are
the supported way to refuse the default Codebuff/Freebuff footer.

Install local enforcement after cloning:

```sh
sh scripts/install-git-hooks.sh
```

## Product constraints

- Production application logic stays in Blood.
- Strictly download-only: zero torrent file payload uploads, zero seeding,
  never serve magnet metadata, no incoming peer listener.
- No telemetry, advertising, or analytics.
- Internet downloads require explicit VPN protection and must fail closed.
- Never claim anonymity or untraceability.
