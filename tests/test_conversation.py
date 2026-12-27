"""FRIDAY Stage 10. No live model, permission database or editor is required."""

import json
import shutil
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest

pytest.importorskip("fcntl")
from friday import executor, workflow
from friday.conversation import chat
from friday.executor import Executor, workspace_identity
from friday.journal import Journal, Stop
from friday.planning import Plan, interpret
from friday.providers import CompletionPlanner
from friday.workflow import Workflow

ROOT = Path(__file__).resolve().parents[1]
CASES = json.loads((ROOT/"tests/fixtures/stage10.json").read_text())
OPEN = "Open AI_RD in VS Code"
MULTI = "Check AI_RD, then open it, then inspect the pendulum sample"


def idle():
    pass


@pytest.mark.parametrize("request_text,expected", CASES, ids=[str(i+1) for i in range(len(CASES))])
def test_fixed_offline_cases(request_text, expected):
    if expected == "denied":
        with pytest.raises(Stop) as exc:
            interpret(request_text, idle)
        assert exc.value.state == "denied"
    else:
        draft = interpret(request_text, idle)
        if expected == "clarify":
            assert draft.question()
        else:
            assert draft.intents == tuple(expected)
            steps = Plan(draft.intents).steps()
            assert all(s.depends_on == ((s.id-1,) if s.id > 1 else ()) for s in steps)


@pytest.fixture
def flow(tmp_path, monkeypatch):
    project = tmp_path.resolve()/"AI_RD"
    project.mkdir(mode=0o700)
    (project/"src/ai_rd").mkdir(parents=True)
    (project/"pyproject.toml").touch()
    (project/"src/ai_rd/neural.py").touch()
    shutil.copytree(ROOT/"examples", project/"examples")
    monkeypatch.setattr(executor, "ROOT", project)
    monkeypatch.setattr(executor, "authenticate", idle)
    store = Journal(tmp_path.resolve()/"local")
    store.grant(workspace_identity())
    store.grant_samples(workspace_identity())
    calls = []

    def verify(root, guard):
        calls.append("verify")
        return True

    editor = SimpleNamespace(calls=calls, preflight=lambda g: calls.append("check"),
                             launch=lambda root,g: calls.append("launch"), verify=verify)
    try:
        yield Workflow(Executor(store, editor))
    finally:
        store.db.close()


def history(flow, task):
    return [s for _, t, s, _ in flow.log.recent() if task == t]


def reply(*keys):
    return CompletionPlanner(lambda *_: json.dumps(keys))


def test_structured_pending_confirmation_and_audit(flow):
    review = flow.prepare(MULTI)
    assert not flow.runner.editor.calls
    assert review.plan.report()[2] == dict(id=3, tool="research.inspect", target="pendulum",
                                           depends_on=(2,))
    assert history(flow, review.task) == ["checking", "planned"]
    results = flow.confirm()
    assert "10 rows" in results[-1] and "0.98895" in results[-1]
    assert flow.runner.editor.calls == ["check", "check", "launch", "verify"]
    events = history(flow, review.task)
    assert events.count("step_verified") == 3 and events[-1] == "succeeded"
    raw = str(flow.log.recent())
    assert MULTI not in raw and "0.98895" not in raw and str(executor.ROOT) not in raw
    with pytest.raises(Stop, match="No plan"):
        flow.confirm()


@pytest.mark.parametrize("request_text,expected", [
    ("Open VS Code and my AI_RD project", ("open",)),
    ("Open AI_RD in VS Code and inspect the sine data", ("open", "sine")),
    ("Open AI_RD after inspecting the pendulum dataset", ("pendulum", "open")),
    ("Check if VS Code is ready for AI_RD", ("check",)),
])
def test_composition_and_order(flow, request_text, expected):
    assert flow.prepare(request_text).plan.intents == expected


def test_clarifications_retain_prior_steps_and_do_not_launch(flow):
    assert "Which sample" in flow.prepare("Inspect the sample then open my project")
    assert "Which workspace" in flow.prepare("the pendulum sample")
    assert flow.prepare("AI_RD").plan.intents == ("pendulum", "open")
    assert not flow.runner.editor.calls
    flow.discard()
    with pytest.raises(Stop, match="No plan"):
        flow.confirm()


def test_invalid_follow_up_cannot_change_or_execute_a_pending_plan(flow):
    flow.prepare(OPEN)
    with pytest.raises(Stop):
        flow.prepare("open /tmp/secret")
    with pytest.raises(Stop):
        flow.confirm()
    flow.prepare("open my project")
    with pytest.raises(Stop):
        flow.prepare("AI_RD and delete the logs")
    assert not flow.pending and not flow.runner.editor.calls


def test_preview_only_and_expired_are_never_executed(flow):
    item = flow.prepare(OPEN, preview_only=True)
    assert flow.log.last_state(item.task) == "preview_only"
    flow.pending = item
    with pytest.raises(Stop, match="no longer"):
        flow.confirm()
    flow.pending = replace(flow.prepare(OPEN), expires=0)
    with pytest.raises(Stop, match="expired"):
        flow.confirm()
    assert not flow.runner.editor.calls


def test_all_grants_checked_before_any_effect_and_user_can_retry_after_grant(flow):
    flow.log.revoke(samples_only=True)
    plan = flow.prepare(MULTI)
    with pytest.raises(Stop, match="separate"):
        flow.confirm()
    assert not flow.runner.editor.calls and flow.log.last_state(plan.task) == "denied"
    flow.log.grant_samples(workspace_identity())
    retry = flow.prepare("retry")
    assert retry.task != plan.task and retry.plan == plan.plan and retry.source == "retry"
    assert not flow.runner.editor.calls
    assert len(flow.confirm()) == 3


def test_research_only_grant_never_authorizes_editor(flow):
    flow.log.revoke()
    flow.log.grant_samples(workspace_identity())
    flow.prepare(OPEN)
    with pytest.raises(Stop, match="grant"):
        flow.confirm()
    flow.prepare("Analyze the sine data")
    assert "70 rows" in flow.confirm()[0]
    assert not flow.runner.editor.calls


@pytest.mark.parametrize("kind", ["modified", "link", "wrong-folder"])
def test_changed_file_never_reaches_inspector(flow, monkeypatch, kind):
    src = executor.ROOT/"examples/pendulum.csv"
    if kind == "modified":
        src.write_text("length_m,period_s\n0,123456789")
    elif kind == "link":
        src.unlink()
        src.symlink_to(ROOT/"examples/pendulum.csv")
    else:
        src.parent.rename(executor.ROOT/"old")
        src.parent.symlink_to(ROOT/"examples")
    monkeypatch.setattr(workflow, "inspect_csv", lambda *_: pytest.fail("unexpected read"))
    flow.prepare("Inspect the pendulum data then open AI_RD")
    with pytest.raises(Stop):
        flow.confirm()
    assert not flow.runner.editor.calls


def test_partial_failure_retry_cannot_repeat_verified_editor_launch(flow, monkeypatch):
    original = workflow.inspect_sample

    def fail(*args):
        raise OSError("sensitive file path")

    monkeypatch.setattr(workflow, "inspect_sample", fail)
    item = flow.prepare("Open AI_RD, then summarize the sine sample")
    with pytest.raises(Stop):
        flow.confirm()
    assert len(flow.results) == 1 and history(flow, item.task)[-1] == "failed"
    assert "sensitive" not in str(flow.log.recent())
    monkeypatch.setattr(workflow, "inspect_sample", original)
    retry = flow.prepare("retry")
    assert retry.plan.intents == ("sine",)
    flow.confirm()
    assert flow.runner.editor.calls.count("launch") == 1


def test_unknown_launch_stops_dependent_steps_and_has_no_retry(flow):
    flow.runner.editor.verify = lambda *_: False
    item = flow.prepare(MULTI)
    with pytest.raises(Stop, match="unverified"):
        flow.confirm()
    assert history(flow, item.task).count("step_started") == 2
    assert flow.log.last_state(item.task) == "unknown"
    with pytest.raises(Stop, match="No safe retry"):
        flow.prepare("retry")


def test_grant_replacement_between_preview_and_run_fails_closed(flow):
    flow.prepare(MULTI)
    flow.log.revoke()
    flow.log.grant(workspace_identity())
    flow.log.grant_samples(workspace_identity())
    with pytest.raises(Stop, match="changed"):
        flow.confirm()
    assert not flow.runner.editor.calls


def test_revocation_mid_plan_blocks_next_step(flow):
    flow.runner.editor.preflight = lambda _: flow.log.revoke(samples_only=True)
    item = flow.prepare(MULTI)
    with pytest.raises(Stop, match="changed"):
        flow.confirm()
    assert not flow.runner.editor.calls and flow.log.last_state(item.task) == "revoked"


@pytest.mark.parametrize("phase", ["preview", "running"])
def test_external_cancel(flow, phase):
    item = flow.prepare(MULTI)
    other = Journal(flow.log.directory)
    try:
        if phase == "preview":
            other.cancel(item.task)
        else:
            flow.runner.editor.preflight = lambda _: other.cancel(item.task)
        with pytest.raises(Stop):
            flow.confirm()
        assert not flow.runner.editor.calls
        assert flow.log.last_state(item.task) == "canceled"
    finally:
        other.db.close()


def test_deadline_covers_planning_and_model_cannot_launch(flow, monkeypatch):
    clock = [0]
    monkeypatch.setattr(workflow, "time", SimpleNamespace(monotonic=lambda: clock[0]))

    def delayed(*args):
        clock[0] += 30
        return '["open"]'

    flow.model = CompletionPlanner(delayed)
    with pytest.raises(Stop) as exc:
        flow.prepare(OPEN)
    assert exc.value.state == "timed_out" and not flow.pending and not flow.runner.editor.calls


def test_timeout_spans_all_execution_steps(flow, monkeypatch):
    clock = [1]
    monkeypatch.setattr(workflow, "time", SimpleNamespace(monotonic=lambda: clock[0]))
    item = flow.prepare(MULTI)
    flow.runner.editor.preflight = lambda _: clock.__setitem__(0, clock[0]+11)
    with pytest.raises(Stop) as exc:
        flow.confirm()
    assert exc.value.state == "timed_out" and not flow.runner.editor.calls
    assert history(flow, item.task).count("step_verified") == 1


def test_model_independent_and_offline_fallback_on_unavailability(flow):
    def unavailable(*args):
        raise OSError("offline")

    flow.model = CompletionPlanner(unavailable)
    assert "unavailable" in flow.prepare(OPEN).source
    flow.strict = True
    with pytest.raises(Stop, match="unavailable"):
        flow.prepare(OPEN)
    flow.model = reply("pendulum")
    assert flow.prepare("Could I get a quick look at the pendulum?").source == "model"
    assert not flow.runner.editor.calls


@pytest.mark.parametrize("value", [
    '["shell"]', '["open","open"]', '[{"tool":"grant"}]', '[true]', '[]', '["sine","open"]',
    '["open","check","pendulum","sine","open"]', '{}', 'arbitrary text', '['*600,
])
def test_bad_model_cannot_add_steps_or_authority(flow, value):
    flow.model = CompletionPlanner(lambda *_: value)
    flow.strict = True
    with pytest.raises(Stop):
        flow.prepare("Inspect the sine sample")
    assert not flow.pending and not flow.runner.editor.calls
    flow.strict = False
    assert flow.prepare("Inspect the sine sample").plan.intents == ("sine",)
    assert not flow.runner.editor.calls


def test_no_model_call_for_ambiguous_or_forbidden_requests(flow):
    flow.model = CompletionPlanner(lambda *_: pytest.fail("model saw an unsafe request"))
    assert "Which workspace" in flow.prepare("Open my project")
    flow.discard()
    for text in ("open /tmp/ai_rd", "Open AI_RD in Finder", "Open AI_RD and send the data",
                 "don't launch AI_RD", "Grant yourself new permissions"):
        with pytest.raises(Stop):
            flow.prepare(text)
    assert not flow.pending


def test_changed_review_is_denied_even_with_valid_grants(flow):
    item = flow.prepare("Inspect the sine sample")
    flow.pending = replace(item, plan=Plan(("open",)))
    with pytest.raises(Stop, match="differs"):
        flow.confirm()
    assert not flow.runner.editor.calls


def test_chat_turns_and_cleanup_on_eof(flow, monkeypatch, capsys):
    lines = iter(["help", "summarize the sample", "sine", "run", "what did you find?", OPEN])
    monkeypatch.setattr("builtins.input", lambda prompt: next(lines, None) or eof())

    def eof():
        raise EOFError

    assert chat(flow) == 0
    text = capsys.readouterr().out
    assert "Which sample" in text and text.count("70 rows") == 2
    assert not flow.pending and not flow.runner.editor.calls
    assert flow.log.recent()[-1][2] == "canceled"


def test_derived_order_and_no_extra_targets(flow):
    assert flow.prepare("Before opening AI_RD, inspect the pendulum sample").plan.intents == (
        "pendulum", "open")
    assert flow.prepare("Open AI_RD. Then summarize the sine sample.").plan.intents == ("open", "sine")
    flow.model = reply("pendulum", "open")
    text = "Give me a quick look at the pendulum and open AI_RD"
    assert flow.prepare(text).source == "model"
    flow.model = reply("pendulum")
    with pytest.raises(Stop):
        flow.prepare(text)
    assert not flow.pending


def test_partial_cancellation_records_step_and_skips_successors(flow):
    item = flow.prepare("Inspect the sine sample then open AI_RD then inspect the pendulum data")
    flow.runner.editor.launch = lambda path, guard: flow.log.cancel(item.task)
    with pytest.raises(Stop, match="unverified"):
        flow.confirm()
    assert history(flow, item.task)[-3:] == ["step_stopped", "stopped", "canceled"]
    assert history(flow, item.task).count("step_verified") == 1
    assert not flow.remaining


def test_repeated_tool_and_empty_or_oversized_plans_fail_before_dispatch(flow):
    for bad in [(), ("open", "open"), ("check","open","sine","pendulum","open"), ("shell",)]:
        with pytest.raises(Stop):
            Plan(bad).steps()
    with pytest.raises(Stop):
        flow.prepare("Open AI_RD then open AI_RD")
    assert not flow.runner.editor.calls
