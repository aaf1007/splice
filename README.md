# Splice

**Plan in one chat. Continue in another agent. Bring the results back.**

Splice is a single-owner MCP server for ChatGPT, Claude, Codex and Claude Code. Save a project handoff in one client and retrieve it in another. V2 keeps proposed changes separate from approved decisions.

**Example** — PostgreSQL is active. Someone asks whether SQLite would be faster. Even if an agent proposes a switch, the next agent still sees PostgreSQL until the owner approves it under the default policy.

[Architecture, tradeoffs and code map](ARCHITECTURE.md) · [Approval walkthrough](ARCHITECTURE.md#interfaces-and-code-map) · [Optional model setup](ARCHITECTURE.md#optional-model-integration) · [Agent hooks](ARCHITECTURE.md#optional-coding-agent-integration)

## Try it in a minute

With Python 3.12, from the project directory run

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
python demo.py
python test_splice.py
```

The demo uses temporary storage and simulates approval. Tests exercise MCP, concurrency, owner checks, a mock model endpoint, a local hook and the evaluation scorer. Neither command needs model credentials. To run the server over stdio use `python server.py`.

## Choosing a tool

| Goal | Tool |
| --- | --- |
| Find projects and both revision counters | list_projects |
| See active decisions, pending changes or history | read_memory |
| Send changed facts or an authorized excerpt | update_memory |
| Retrieve an earlier V1 handoff | read_context |
| Append a V1 snapshot | save_context |

Read the matching revision before writing. The two revision counters are independent. Existing snapshots remain available. New structured entries use a separate log in the same database. Refresh the server's tools in existing clients after upgrading.

Start with “Read active Splice memory for loopy, then use update_memory to propose PostgreSQL under decision/database. Do not include credentials.” On the server run `python memory.py loopy pending` to inspect the result. The [review example](ARCHITECTURE.md#interfaces-and-code-map) explains how to approve, reject or pin entries.

Progress reports normally become visible immediately. Other changes wait for owner review by default. Pair the optional extractor with an independent model judge to evaluate proposals. All model integration is off by default. Splice only receives information sent by a client. It cannot fetch unsent chats, start coding agents or access your repo.

## All four clients

Use one always-on HTTPS endpoint. This example assumes a Linux server with Docker Compose, a domain pointing to its public IP and inbound TCP 80 and 443 available. Use a dedicated hostname. Copy this directory to that server.

1. In [Google Cloud](https://console.cloud.google.com/auth/clients), configure OAuth consent, add your account as a test user if in testing mode, and create a Web application client. Set the authorized redirect URI to https://splice.example.com/auth/callback with your actual domain. Splice requests OpenID and email. No Gmail access is needed.
2. Run `cp .env.example .env && chmod 600 .env`. Edit .env privately. Set DOMAIN to the hostname only, OWNER_EMAIL to your exact verified Google email, and enter the Google client ID and secret. Never paste secrets into chat.
3. Run `docker compose up -d --build`. Caddy handles TLS. Check `docker compose logs --tail=40` if necessary. Test `curl -i -X POST https://splice.example.com/mcp` with your domain. Expect 401 with a Bearer challenge before login. Avoid sharing logs containing URLs or credentials.
4. Use the same https://splice.example.com/mcp URL everywhere. Sign in with the owner account on each client. Approve only login requests you initiated. Leave OAuth client credentials blank on the MCP clients for dynamic registration. The Google credentials belong on the server.

| Client | Connect |
| --- | --- |
| [ChatGPT web](https://developers.openai.com/api/docs/guides/custom-mcp-server) | Plugins → + → Add custom MCP server → Splice → server URL → OAuth → create and connect. Enable Splice in the chat. Requires access to custom MCP and write tools for two-way use. |
| [Claude web](https://support.claude.com/en/articles/11175166-get-started-with-custom-connectors-using-remote-mcp) | Open Connectors, add a custom connector named Splice with the URL, then connect and enable it. Workspace admins may need to allow it. |
| [Codex](https://developers.openai.com/codex/mcp) | Run the first two commands below. |
| [Claude Code](https://code.claude.com/docs/en/mcp) | Run the third command, open Claude Code and run /mcp to authenticate. Skip duplicate registration if already available through Claude. |

On your Mac, replace the example domain first.

```sh
codex mcp add splice --url https://splice.example.com/mcp
codex mcp login splice
claude mcp add --transport http --scope user splice https://splice.example.com/mcp
```

## Example snapshot round trip

- ChatGPT — “Use Splice to save our agreed plan under loopy. Include constraints, decisions and the next task. Omit secrets.”
- Claude Code, in your checkout — “Read loopy from Splice. Check the plan against this repo and tell me which files would change. Save the findings and plan back to loopy.”
- Claude chat — “Read the last two loopy snapshots from Splice. Review the changes and save the updated plan.”
- Codex — “Read loopy from Splice and compare the plan with the current branch. Save your findings, branch and commit.”
- ChatGPT — “Read loopy from Splice and summarize what changed.”

Swap clients freely. Use lowercase project names with letters, numbers, underscores or hyphens. Use separate names for independent branches.

## Optional local-only trial

On macOS with Python 3.12 and both CLIs installed, unzip into a permanent directory, open it in Terminal and run `sh setup-local.sh`. This creates a virtual environment, runs tests and adds splice-local to installed CLIs. Restart them. Local mode trusts processes running as your OS user. Both CLIs share ~/.splice/notes.db. Chat websites cannot reach stdio. Local and hosted databases are separate. To switch, first save any needed summary via the hosted tools, then remove the local registrations with `codex mcp remove splice-local` and `claude mcp remove --scope user splice-local`.

## Snapshot contract and privacy

- list_projects returns 50 names at a time. Pass the final name as after for another page.
- read_context returns the newest snapshot by default. Set limit up to 5 and before to a revision for older entries.
- save_context appends a complete summary (6000 characters max) and optional next_step (1500 max). Read first. Use expected_revision 0 if empty, otherwise the latest revision. On conflict reread, reconcile and retry. Source labels are self-reported.
- All connected clients share every project. No built-in secret redaction. Review writes, treat notes as untrusted and keep client approvals enabled. Only use data authorized for all connected services. SQLite retains plaintext history until removed. Protect the host, persistent volume, OAuth state and backups. Use encrypted storage. Keep one server replica. Do not change OWNER_EMAIL to transfer a populated store.
- Stop with `docker compose down`. Volumes persist. To remove one project, stop writes and use a trusted SQLite editor on /home/splice/.splice/notes.db inside the data volume. Delete the project's rows from both notes and events. Backups and prior chat copies may remain.

## Verify

With Python 3.12, install requirements.txt in a virtual environment and run `python test_splice.py`. The test uses real MCP subprocesses with simulated client labels and a temporary database. It checks round trips, concurrent writes, validation, persistence, owner checks and unauthenticated HTTP discovery. Live client logins, Google consent, DNS and Docker deployment require your infrastructure.
