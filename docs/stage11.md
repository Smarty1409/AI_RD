# FRIDAY · Personal memory

Memory is optional and works offline. Anyone using the signed-in owner's
account can invoke its local CLI. The database is stored under
`~/Library/Application Support/FRIDAY/executor.sqlite3`. Do not enter
credentials, passwords, tokens, private keys or sensitive personal text.

## Start with an explicit grant

Run these commands in the editable AI_RD checkout. With no memory grant,
ordinary Stage 10 requests still work. A grant persists across restarts.

| Command | Effect |
|---|---|
| `friday grant --memory read` | Inspect and recall existing records. Also downgrades an existing write grant. |
| `friday grant --memory write` | Read, create, correct and delete records. Record verified chat task sequences. |
| `friday revoke --memory` | Disable reading, editing and recording while retaining stored records. |
| `friday revoke` | Remove all local grants, including memory, microphone and YouTube access. |
| `friday status` | Check active grants and recent redacted audit events. |

Memory access grants no authority to open VS Code or inspect a CSV.
The separate `friday grant` and `friday grant --research` controls still
apply. Chat still requires confirmation of the displayed steps.

## Save and inspect facts

```sh
.venv/bin/friday grant --memory write
.venv/bin/friday memory add preference sample pendulum
.venv/bin/friday memory add app studio vscode
.venv/bin/friday memory add project lab ai_rd
.venv/bin/friday memory add workflow morning sine,pendulum
.venv/bin/friday memory list
.venv/bin/friday memory search morning --json
.venv/bin/friday plan "Open lab in studio" --planner offline --json
.venv/bin/friday chat --planner offline
```

Try **What do you remember?**, **Inspect my preferred sample**, **Run my
morning workflow**, **Show task history** or **Repeat my last task**.
The plan source distinguishes confirmed preferences, registrations,
saved workflows, observed history and temporary context. Type **cancel**
to discard a preview or **run** to authorize the displayed sequence.

### Supported fields

| Kind | Name | Value |
|---|---|---|
| `preference` | `sample` | `pendulum` or `sine` |
| `preference` | `project` | `ai_rd` for “open my project” |
| `preference` | `editor` | `vscode` for “open AI_RD in my preferred editor” |
| `app` | personal alias | `vscode` |
| `project` | personal alias | `ai_rd` |
| `workflow` | personal alias | One to four distinct operations from `check`, `open`, `pendulum`, `sine` in execution order, separated by commas |
| `history` | ordered sequence | Maintained by successful confirmed chat tasks only. Can be forgotten. |

Aliases use one or two non-reserved words of 2–12 ASCII letters each.
Aliases are case-insensitive. Each application, project or workflow
sequence has at most one alias. This release registers names for the
existing tools. It cannot add a new executable, folder, file or shell action.

## Confirmed, uncertain and temporary information

An explicit `memory add` is confirmed by default. In chat, **Remember that my
preferred sample is sine** creates a confirmed choice if no conflicting
preference exists. To keep an unconfirmed suggestion for review only, use
an unused field or alias and `--uncertain`.

```sh
.venv/bin/friday memory add preference editor vscode --uncertain --days 3
.venv/bin/friday memory list --json
```

Uncertain entries appear in the inventory and cannot influence a plan or
ranked search. They expire after seven days by default. A confirmed fact
has no default expiry. Use `--days 1` through `--days 3650` to set one.
Expired rows are immediately excluded from retrieval and removed on later
successful writes in their scope.

**Use sine for this session** overrides the default sample in this chat.
**Clear session preference** removes the override. This setting lives in
memory only and becomes invalid after a grant change. An explicitly named
sample takes precedence. If you actually run a sample task with write
access, its verified operation can still appear in task history.

## Correct or forget a fact

Use the integer revision printed by `memory list`. In the following examples
replace each uppercase placeholder with the current number, omitting the
displayed `#`. Every successful correction produces a new revision.

```sh
.venv/bin/friday memory correct SAMPLE_REVISION sine
.venv/bin/friday memory correct EDITOR_REVISION vscode
.venv/bin/friday memory correct PROJECT_REVISION ai_rd --name research
.venv/bin/friday memory forget CURRENT_REVISION
```

Correction confirms the value unless `--uncertain` is supplied. It retains
an existing deadline unless you provide a new duration. A duplicate
cannot create another current record. Conflicting or stale changes fail.
Forgetting removes the personal record. The separate operational journal
retains the actions that occurred and redacted memory events. It is never
used to rebuild deleted facts. The local database uses SQLite secure
deletion. Copies in backups, terminal history and OS snapshots may remain.

## Retrieval, history and privacy

Search ranks exact name matches, distinct matching words, name overlap,
confirmed status, verified use count, recency and revision in that order.
Use `memory search workflow --limit 5` to rank saved workflows. Only
unexpired history contributes usage counts. The default limit is five
and the maximum is 25. Fuzzy search results never select an action.

Task history aggregates by exact ordered sequence. Each completion updates
the count and restarts a 30-day expiry. This is a lifetime count since the
previous expiry or deletion, rather than a sliding count over individual
timestamps. Standalone previews, failed tasks and preexisting audit events
are excluded. Read-only access collects no new history.

The store accepts catalog values, filters credential-like labels and
rejects arbitrary text. A short ordinary word may itself be a secret.
Never use one as an alias. The private database is scoped to the owner
and checkout, without application-level encryption. The
[architecture decision](decisions/0006-owner-controlled-memory.md)
describes the trust and recovery limits.

## Verification

On the local M2 Mac, `.venv/bin/python -W error -m pytest -q` passed **500
tests**, including 454 existing tests and 46 memory tests. A forced exit
between row replacement and audit commit recovered the previous revision
in the next process. Tests also covered old database migration, competing
writers, permission downgrades, isolated account directories and checkout
scopes, stale previews, expiry, ranking and rejection of synthetic secrets.

Four independent live CLI chats demonstrated a temporary sine choice,
restoration of a persistent pendulum preference, a saved two-step workflow
and a repeat request. Both workflow executions produced one history record
with a count of two. The live correction persisted across processes and a
stale correction failed. All synthetic live records were forgotten and the
test grants revoked. The independent Stage 7 verifier reproduced all 3,384
fit scores and 4,320 selection outcomes. No device or voice service was added.
