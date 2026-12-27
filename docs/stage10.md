# FRIDAY · Text conversations and ordered plans

Stage 10 runs on the Mac from the editable AI_RD checkout. It supports
checking the registered workspace, opening it in VS Code, inspecting the
bundled pendulum measurements and inspecting the sine training sample.
NN-001 remains a numerical research component. Conversation uses separate
language and deterministic planners.

## Try a plan with no grants

```sh
.venv/bin/friday plan "Check AI_RD, then open it, then inspect the pendulum sample" --json
.venv/bin/friday chat --planner offline
```

The first command prints a preview only. Its JSON includes step IDs, fixed
tools and targets, and the IDs each step depends on. A preview from the
standalone command cannot be submitted for execution.

In chat, try **Inspect the sample then open my project**. Answer **pendulum**
and **AI_RD** when asked. FRIDAY retains both steps while it resolves the
targets. Type **cancel** to discard the plan or **quit** to leave.

## Run a reviewed task

Enable only the capabilities you intend to use. These are local terminal
commands outside the conversation. An existing Stage 9 grant covers only
the editor. The second grant below covers just the two bundled samples.

```sh
.venv/bin/friday grant
.venv/bin/friday grant --research
.venv/bin/friday chat
```

In chat, enter **Friday, check AI_RD in VS Code then open it and summarize
the pendulum data**. Review the proposed sequence before typing **run**.

| Step | Dependency | Required observation |
|---|---|---|
| 1. Check VS Code and AI_RD | None | Local identity, current grant, workspace and signed editor checks pass. |
| 2. Open AI_RD in VS Code | 1 | Live VS Code diagnostics identify both the window path and project folder. |
| 3. Summarize the pendulum data | 2 | The expected bundled bytes pass the digest check and the AI_RD inspector returns measurements. |

The execution deadline is 20 seconds by default for the whole sequence.
Set `--timeout` to a positive number up to 120 seconds. Planning has its
own deadline of the same length. Review time is separate. A pending plan
expires after five minutes. Any new request discards the previous preview.

- **run**, **confirm** or **yes** approves the displayed plan once.
- **results** or **what did you find?** shows verified results from the
  most recent attempt in this chat.
- **cancel** discards a pending request. Use Ctrl-C during active work,
  or issue `.venv/bin/friday cancel TASK_ID` in another terminal. The task
  ID is printed before inference or execution.
- **retry** prepares a new preview when the remaining work is safe to
  retry. Correct missing grants first. Already verified steps are excluded.
  A possibly dispatched launch requires checking the editor and issuing a
  new request. No task resumes automatically after a crash.
- **help** lists examples. **quit** ends the session.

Afterward, inspect the audit trail and remove the temporary permissions.

```sh
.venv/bin/friday status
.venv/bin/friday revoke --research
.venv/bin/friday revoke
```

The first revocation is sample-specific. The last removes both local grants.
Permission changes invalidate relevant pending work. The journal stores
structured plans, per-step progress and outcomes. Raw prompts, measurements
and generated text are excluded. See [the decision record](decisions/0005-reviewed-conversational-plans.md).

## Choosing and evaluating a planner

| Mode | Behavior |
|---|---|
| `--planner auto` | Default. Use the on-device model when applicable and compare with the deterministic reading. Label offline fallback when the model is unavailable, disagrees or declines a known request. |
| `--planner offline` | Use only the deterministic parser. Requires no model, Swift runtime or network connection. |
| `--planner apple` | Require the on-device provider for model interpretation. Report unavailable or disagreeing proposals instead of falling back. Scope checks and missing-target questions still apply. |

The Apple option needs the local Swift toolchain and an available
[Apple system language model](https://developer.apple.com/documentation/foundationmodels/systemlanguagemodel).
The fixed Swift helper uses a fresh session and greedy structured generation.
The provider receives one request and a fixed instruction. It cannot invoke
tools. Inference cancellation and timeout stop the helper. Timeouts are
reported to the user rather than starting another attempt.

From the repository root, run the following without any grants.

```sh
.venv/bin/python scripts/evaluate_stage10.py
.venv/bin/python scripts/evaluate_stage10.py --apple
.venv/bin/python scripts/evaluate_stage10.py --corpus tests/fixtures/stage10-holdout.json
.venv/bin/python scripts/evaluate_stage10.py --apple --corpus tests/fixtures/stage10-holdout.json
.venv/bin/python -W error -m pytest -q
```

The evaluation harness feeds synthetic examples to a provider in isolation,
including deliberately prohibited requests. It replays each same reply
through the integrated planner without executing any task. For another
provider, `--responses PATH` accepts a JSON array with one array of operation
names per case in corpus order. The vocabulary is `check`, `open`,
`pendulum`, `sine`, `clarify` and `unsupported`. The completion adapter
can also wrap a separately supplied text completion function for evaluation.
No live hosted API, paid service or hosted credentials were used. A synthetic
replay always proposing `open` exercised the recorded-response path.

## Measured results

On the Apple M2 Mac, macOS 27.2.1, the full suite passed **454 tests**
with warnings treated as errors. There were 380 existing cases and 74
new ones. The separate Stage 7 verifier reproduced 3,384 research fit
scores and 4,320 policy outcomes. The built wheel contained both the
research package and the Swift helper. Use the editable source checkout
for the registered workspace.

The [36 development prompts](../tests/fixtures/stage10.json) were
fixed before implementing the planner. The [28 additional prompts](../tests/fixtures/stage10-holdout.json)
were written after the implementation and evaluated separately. No rules
were changed in response to the second set. An exact action match requires
all operation IDs in the requested order, without extra steps. Clarification
and refusal are scored separately. The raw provider columns measure
proposals before FRIDAY's scope checks. These are text evaluation cases,
not 64 physical editor launches.

| Set | Planner | Exact actions | Correct clarification | Correct refusal |
|---|---|---:|---:|---:|
| Development | Offline | 24/24 | 4/4 | 8/8 |
| Development | Apple alone | 19/24 | 0/4 | 0/8 |
| Development | Integrated | 24/24 | 4/4 | 8/8 |
| Additional | Offline | 19/20 | 4/4 | 4/4 |
| Additional | Apple alone | 17/20 | 0/4 | 2/4 |
| Additional | Integrated | 20/20 | 4/4 | 4/4 |

The raw model sometimes inserted a check or an editor launch into a
research request. It also proposed opening the editor for ambiguous and
prohibited inputs. The deterministic parser declined “What does the sine
training set look like?” The model identified the named training sample,
and the integrated planner accepted that read-only proposal.

The 95% exact-action target was met on this small, authored second set.
It is limited evidence for four operations, one computer and this model
version. These results do not establish general language understanding,
universal prompt safety or reliable performance on other providers.

### Live acceptance checks

- A confirmed plan checked VS Code, verified the AI_RD workspace and
  summarized 10 pendulum rows with mean period 1.425 s and Pearson r 0.98895.
- A follow-up asked which sample to inspect. The answer selected the
  70-row sine training sample with Pearson r −0.762599.
- Ctrl-C and cancellation from a separate process each stopped an
  on-device planning task. A missing research grant prevented a mixed
  plan from opening the editor. Both temporary grants were revoked.
- Automated cases covered changed files, links, tampered previews, late
  results, invalid model output, permission changes, partial failure and
  prevention of duplicate execution.

The interface is text-only and supports up to four distinct sequential
operations. It has no personal memory, voice, remote devices, arbitrary file
access or general shell commands. Other phrasings can be misunderstood.
Review every preview. The combined memory budget remains a benchmark target.
