# Splice V2 engineering guide

## What happens when someone asks “Would SQLite be faster?”

Assume PostgreSQL is already active. A model might misread that question as a decision. Even a valid call to update_memory cannot change the active database by default. A pending proposal remains separate until the owner reviews it. If the optional judge rejects the proposal, only the audit history changes.

Run `python demo.py` for a reproducible example. It simulates the owner's approval using a temporary database. It never touches real project memory.

```mermaid
flowchart TD
    Client[Chat or coding agent] -->|changes| Validate[Validate deltas]
    Client -->|authorized excerpt| Extract[Optional extractor]
    Extract --> Validate
    Validate -->|valid batch| Review{Judge configured?}
    Review -->|yes| Judge[Check each change]
    Review -->|no| Policy[Apply policy]
    Judge --> Policy
    Policy --> Lock{Revision still current?}
    Lock -->|no| Retry[Return conflict]
    Lock -->|yes| Store[(SQLite events)]
    Owner[Owner review CLI] --> Lock
    Store --> Read[Active, pending or history]
    Read --> Client
```

### Trace a decision

| Revision | Event | Active database | Pending |
| --- | --- | --- | --- |
| 1 | Agent proposes PostgreSQL | None | PostgreSQL |
| 2 | Owner approves proposal 1 | PostgreSQL | None |
| 3 | Agent proposes SQLite | PostgreSQL | SQLite |
| 4 | Owner approves proposal 3 | SQLite | None |

Revision 4 targets proposal 3 and references previous active revision 2. Revision 2 remains available in history. Supersession is derived from a later activation for the same project, category and key. The active view never chooses the latest message indiscriminately.

## Interfaces and code map

| Module | Responsibility |
| --- | --- |
| server.py | FastMCP registration, OAuth owner check, model orchestration and legacy snapshots |
| memory.py | Schema, append-only transitions, query views and review CLI |
| reasoning.py | Structured extraction and separate judge requests with schema validation |
| stop_hook.py | Optional, marked local progress from coding agents |
| evaluate.py | Labeled database-switch cases and scorer |
| test_memory.py and test_splice.py | Policy, mock provider, process, concurrency and auth tests |

**Read** with `read_memory(project, view="active", before=0, limit=10)`. Pages descend by revision. Follow next_before until null, keeping view fixed. If revision changes between pages restart the read. Pending items have no authority. History includes rejections, obsolete proposals and all previous values. The action field describes an event, not its present status.

**Write** with `update_memory`. A new project starts at zero. A batch accepts one to ten different category/key pairs. The same key must be used consistently. A split between database and db creates two distinct records. The server has no semantic alias resolver.

```json
{
  "project": "loopy",
  "source": "codex",
  "expected_revision": 0,
  "changes": [
    {"category": "decision", "key": "database", "value": "PostgreSQL"},
    {"category": "progress", "key": "tests", "value": "Unit tests passed locally"}
  ]
}
```

The default result has project revision 2. Proposal 1 awaits review while progress 2 is active. The stored value is plain text up to 1500 characters. Categories are goal, decision, constraint, blocker, next_step and progress. A repeated active value is a no-op. Repeated pending proposals can coexist until resolved. An approval makes competing proposals on that key stale. Rejection closes only its target.

**Review** on the database host. For the preceding example run these commands from the checkout using the same virtual environment as Splice. In Docker prefix each command with `docker compose exec splice`.

```sh
python memory.py loopy pending
python memory.py loopy approve 1 --expected 2
python memory.py loopy active
python memory.py loopy pin 3 --expected 3
python memory.py loopy unpin 4 --expected 4
python memory.py loopy history
```

The positional number selects an event. The expected number always means the latest project memory revision. Use reject instead of approve to decline. Pinning blocks replacements including auto-approved changes. Unpinning invalidates old proposals for that key. Submit a fresh proposal. Use --before for older pages. Approval is separate from MCP and accessible to anyone with shell access and permission to write the database. An agent with unrestricted shell access on that host can bypass the separation. For enforceable isolation keep the owner shell and database on a separate trusted host.

## Decisions and tradeoffs

1. **Store deltas and retain history.** Rewriting a summary can silently drop unrelated decisions. Structured entries change independently and history keeps previous values. The tradeoff is database growth and a need for stable keys. No full transcripts, embeddings, automatic expiry or destructive compaction.
2. **Keep the V1 contract.** Existing notes and revisions stay intact. The events table is added on first access. A legacy summary can contradict a decision. Clients should prefer active structured memory and use snapshots as background. Never interpret text as authorization to run commands.
3. **Serialize only the final write.** The server checks revision before inference and again under BEGIN IMMEDIATE. Every accepted event advances the project counter. Model calls happen outside the lock. A stale writer must reread and reconcile. All events in a batch commit together, including rejection records. Project-wide revisions can cause unrelated changes to conflict. This is a deliberate tradeoff for a small, single-owner database.
4. **Separate interpretation and authority.** One model proposes, an optional second call reviews, Python applies rules, SQLite persists them. Model agreement can still be wrong. The server cannot authenticate a quoted user message. Avoid auto-approval for important decisions.
5. **Limit automatic capture.** MCP clients choose what to send. A hook can capture a designated progress line. There is no direct access to private ChatGPT or Claude history, no cross-device push and no background transcript reader.

## Policy in evaluation order

| Condition | Result |
| --- | --- |
| Invalid batch or stale revision | Error, no event |
| Same as active value | Unchanged |
| Judge rejects | Rejection recorded |
| Pinned key or uncertain verdict | Pending |
| Progress | Active report |
| Explicit positive verdict and auto-approval enabled | Active |
| Everything else | Pending |

Active progress is an agent's claim about work. It has a different category from a decision, even if an agent mislabels its content. Pin important keys and verify reports against code or tests.

## Optional model integration

No model is needed for structured deltas. For text extraction provide excerpt instead of changes. When both are supplied the excerpt is evidence for judging the provided changes. Configure environment variables for the server process, or edit .env for Docker Compose.

| Variable | Meaning |
| --- | --- |
| SPLICE_API_URL | Trusted OpenAI-compatible base URL ending in /v1. Use HTTPS, or loopback HTTP for a local server. Set explicitly in Docker. |
| SPLICE_API_KEY | Optional bearer credential for that endpoint. Keep out of Git. |
| SPLICE_EXTRACT_MODEL | Model ID for converting up to 6000 characters into zero or more deltas |
| SPLICE_JUDGE_MODEL | Model ID for an independent review of each change |
| SPLICE_AUTO_APPROVE | Defaults to 0. Set to 1 only to accept the risk of judge-approved replacements. |

The endpoint must support POST /chat/completions with JSON object mode and temperature zero. The extractor receives the excerpt and up to 20 recent active entries. The judge receives the excerpt, candidate and prior value. These calls can transmit project data and incur charges. The database stores deltas and verdicts including rejected values. It does not store a separate copy of the excerpt. Source labels are self-reported. Missing evidence, provider failure or invalid judge output yields uncertain. Extraction errors stop the write. With ten changes, extraction plus sequential reviews can take eleven requests and exceed a client's timeout. Check history before retrying.

### Measuring whether the judge earns its cost

Run `python evaluate.py` to check the scoring logic with deliberately simplistic scripts. This is a test fixture. Run `python evaluate.py --live` with both models configured for a real comparison. The live run sends only the twelve synthetic cases and synthetic current state. Both variants use the same extracted candidates. It scores exact database values for decision/database. It does not measure other keys or production reliability.

Compare false switches first, then missed changes, wrong targets, latency and provider-reported token usage. Count failures separately. The command exits nonzero on model errors. Multiply usage by the configured provider's rates for cost. Evaluate on additional held-out examples from your own workflow before enabling automatic decisions. Repeat runs to assess variation. No live-model accuracy or cost is assumed.

## Optional coding-agent integration

Both [Codex](https://learn.chatgpt.com/docs/hooks) and [Claude Code](https://code.claude.com/docs/en/hooks) support Stop hooks. Merge this example into the appropriate hook configuration for your installed client. Replace paths with absolute paths, set your own project slug and choose codex or claude-code. Keep the executable in a trusted checkout.

```json
{
  "hooks": {
    "Stop": [{
      "hooks": [{
        "type": "command",
        "command": "/opt/splice/.venv/bin/python /opt/splice/stop_hook.py loopy codex /work/loopy"
      }]
    }]
  }
}
```

Instruct the agent to finish authorized handoffs with one line such as `SPLICE_PROGRESS: Added search tests and reproduced the timeout`. Only this line is persisted. This is an opt-in convention and a model can generate a marker incorrectly. Only enable in trusted projects. Exact working directory must match. The hook skips unmarked, repeated continuation and oversized messages. It writes a local progress key named for the client using the same pin and revision checks, without invoking a judge. It cannot deliver directly to a hosted server. For hosted handoffs use the MCP tools from both clients.

## Operational boundary

One owner, one SQLite file, one server replica. A new deployment needs TLS and Google OAuth for remote clients. Back up the database with SQLite's backup API before upgrading. Test restore separately. V1 can read the notes table after rollback but cannot see structured events. Keep data and credentials out of public forks. Logs, client histories and backups may outlive deletion. The test suite uses simulated clients, fake Google settings and a loopback model stub. Deployment, real OAuth consent and model quality require separate verification.
