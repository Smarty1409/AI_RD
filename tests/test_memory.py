"""Owner-scoped memory tests. All databases and synthetic secrets are test fixtures."""

import json
import sqlite3
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

pytest.importorskip("fcntl")
from friday import executor, memory, workflow
from friday.journal import Journal, Stop
from friday.memory import DAY, Memory, MemoryReader
from friday.recall import Context

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def store(tmp_path, monkeypatch):
    monkeypatch.setattr(executor, "authenticate", lambda: None)
    monkeypatch.setattr(executor, "workspace_identity", lambda: "workspace-one")
    db = Journal(tmp_path.resolve()/"private")
    try:
        local = Memory(db)
        local.grant("write")
        yield local
    finally:
        db.db.close()


@pytest.fixture
def flow(store):
    def forbidden(*args):
        pytest.fail("An editor or language model was called unexpectedly")

    editor = SimpleNamespace(launch=forbidden, preflight=forbidden)
    return workflow.Workflow(executor.Executor(store._log, editor),
                             model=SimpleNamespace(propose=forbidden))


def test_creation_duplicate_conflict_correction_and_forget(store):
    item = store.save("preference", "SAMPLE", " Pendulum ")
    assert store.save("preference", " sample ", "pendulum") == item
    for uncertain in (True, False):
        with pytest.raises(Stop, match="already exists"):
            store.save("preference", "sample", "sine", uncertain=uncertain)
    fixed = store.save(None, None, "sine", revision=item.revision)
    assert fixed.revision != item.revision and store.inventory() == (fixed,)
    assert not store.search("pendulum")
    store.forget(fixed.revision)
    replacement = store.save("preference", "sample", "sine")
    assert replacement.revision > fixed.revision
    with pytest.raises(Stop, match="stale"):
        store.forget(fixed.revision)
    assert store.inventory() == (replacement,)


def test_concurrent_connection_cannot_overwrite_stale_revision(store):
    old = store.save("workflow", "morning", "check,open")
    db2 = Journal(store._log.directory)
    try:
        other = Memory(db2)
        assert other.inventory() == (old,)
        fresh = store.save(None, None, "sine", revision=old.revision)
        with pytest.raises(Stop, match="stale"):
            other.save(None, None, "open", revision=old.revision)
        assert other.inventory() == (fresh,)
        other.grant("read")
        with pytest.raises(Stop, match="write"):
            store.forget(fresh.revision)
    finally:
        db2.db.close()


def test_expired_records_never_resolve_or_conflict(store, monkeypatch):
    clock = [1700000000]
    monkeypatch.setattr(memory, "time", SimpleNamespace(time=lambda: clock[0]))
    item = store.save("preference", "sample", "pendulum", days=1)
    tentative = store.save("workflow", "morning", "open", uncertain=True)
    assert tentative.expires == clock[0]+7*DAY
    assert store.current([item.revision])
    clock[0] += DAY
    assert not store.current([item.revision]) and not store.search("sample")
    assert store.inventory() == (tentative,)
    assert not Context(store).resolve("inspect my preferred sample")
    new = store.save("preference", "sample", "sine")
    assert new.revision > item.revision and len(store.inventory()) == 2
    clock[0] += 6*DAY
    assert store.inventory() == (new,)


@pytest.mark.parametrize("days", [0, -1, 1.5, 3651, True])
def test_invalid_expiry_does_not_destroy_previous_value(store, days):
    original = store.save("preference", "sample", "sine")
    with pytest.raises(Stop):
        store.save(None, None, "pendulum", revision=original.revision, days=days)
    assert store.inventory() == (original,)


def test_uncertainty_requires_explicit_confirmation(store):
    guess = store.save("workflow", "focus", "check,open", uncertain=True)
    reader = MemoryReader(store._log)
    assert guess.state == "uncertain" and store.inventory() == (guess,)
    assert not reader.search("focus") and not reader.exact("workflow", "focus")
    assert not hasattr(reader, "save") and not hasattr(reader, "grant")
    with pytest.raises(Stop, match="confirmed"):
        Context(reader).resolve("Run my focus workflow")
    confirmed = store.save(None, None, guess.value, revision=guess.revision)
    assert confirmed.state == "confirmed" and confirmed.expires == guess.expires
    assert Context(reader).resolve("Run my focus workflow").intents == ("check", "open")


def test_alias_uniqueness_and_relevance_ranking(store):
    lab = store.save("project", "Lab", "AI_RD")
    setup = store.save("workflow", "Lab setup", "check,open")
    studio = store.save("app", "Studio", "VS Code")
    assert store.search("lab") == (lab, setup)
    assert store.search("lab setup", limit=1) == (setup,)
    assert store.search("AI RD") == (lab,)
    assert store.search("studio") == (studio,)
    assert not store.search("nothing here")
    with pytest.raises(Stop):
        store.search("lab", limit=0)
    for row in [("workflow","LAB","sine"), ("workflow","copycat","check, open"),
                ("app","secondary","vscode"), ("project","science","ai_rd")]:
        with pytest.raises(Stop):
            store.save(*row)


def test_registered_aliases_resolve_without_bypassing_editor_policy(store, flow):
    project = store.save("project", "lab", "AI_RD")
    editor = store.save("app", "studio", "VS Code")
    preview = flow.prepare("Open lab in studio")
    assert preview.plan.intents == ("open",)
    assert preview.recall.revisions == (project.revision, editor.revision)
    with pytest.raises(Stop, match="grant"):
        flow.confirm()
    assert store.last_task() is None
    assert "studio" not in str(store._log.recent()) and "lab" not in str(store._log.recent())


def test_project_and_editor_preferences(store, flow):
    store.save("preference", "project", "AI_RD")
    store.save("preference", "editor", "vscode")
    assert flow.prepare("Open my preferred project in my usual editor").plan.intents == ("open",)
    flow.discard()
    assert flow.prepare("check my project").plan.intents == ("check",)


def test_access_controls_and_workspace_isolation(store, monkeypatch):
    item = store.save("preference", "sample", "sine")
    reader = MemoryReader(store._log)
    store.grant("read")
    assert reader.search("sample") == (item,)
    with pytest.raises(Stop):
        store.save("app", "studio", "vscode")
    with pytest.raises(Stop):
        Context(reader).set_sample("pendulum")
    with pytest.raises(Stop):
        store.forget(item.revision)
    monkeypatch.setattr(executor, "workspace_identity", lambda: "workspace-two")
    with pytest.raises(Stop):
        reader.search("sample")
    store.grant("write")
    assert not store.inventory()
    with pytest.raises(Stop):
        store.forget(item.revision)
    store.save("preference", "sample", "pendulum")
    monkeypatch.setattr(executor, "workspace_identity", lambda: "workspace-one")
    store.grant("read")
    assert store.inventory() == (item,)
    store.revoke()
    for call in (store.inventory, lambda: reader.search("sample"), reader.last_task,
                 lambda: store.save("project","lab","ai_rd")):
        with pytest.raises(Stop):
            call()


def test_os_authentication_is_rechecked_for_preexisting_handles(store, monkeypatch):
    def denied():
        raise Stop("denied", "owner changed")

    monkeypatch.setattr(executor, "authenticate", denied)
    for call in (store.inventory, lambda: store.grant("write"), store.revoke,
                 lambda: store.save("app","codeword","vscode")):
        with pytest.raises(Stop, match="owner changed"):
            call()


def test_temporary_overrides_only_one_conversation_and_is_cleared_on_regrant(store):
    store.save("preference", "sample", "pendulum")
    first, second = Context(store), Context(store)
    first.set_sample("sine")
    assert first.resolve("inspect the sample").intents == ("sine",)
    assert second.resolve("inspect my preferred sample").intents == ("pendulum",)
    assert first.resolve("inspect the pendulum sample") is None
    assert len(store.inventory()) == 1
    store.revoke()
    store.grant("write")
    assert first.resolve("inspect my sample").intents == ("pendulum",)
    assert not first.temporary()


@pytest.mark.parametrize("change", ["forget", "correct", "regrant", "expire"])
def test_stale_preview_cannot_execute(store, flow, monkeypatch, change):
    clock = [1700000000]
    monkeypatch.setattr(memory, "time", SimpleNamespace(time=lambda: clock[0]))
    store._log.grant_samples(executor.workspace_identity())
    item = store.save("workflow", "morning", "sine", days=1)
    preview = flow.prepare("Run my morning workflow")
    if change == "forget":
        store.forget(item.revision)
    elif change == "correct":
        store.save(None, None, "pendulum", revision=item.revision)
    elif change == "regrant":
        store.revoke()
        store.grant("write")
    else:
        clock[0] += DAY
    monkeypatch.setattr(workflow, "inspect_sample", lambda *_: pytest.fail("stale action"))
    with pytest.raises(Stop) as exc:
        flow.confirm()
    assert exc.value.state == "revoked"
    assert not flow.remaining and store._log.last_state(preview.task) == "revoked"


def test_history_requires_success_and_retains_only_aggregates(store, flow, monkeypatch):
    clock = [1700000000]
    monkeypatch.setattr(memory, "time", SimpleNamespace(time=lambda: clock[0]))
    store.save("workflow", "study", "pendulum,sine")
    flow.prepare("Run my study workflow")
    with pytest.raises(Stop, match="research"):
        flow.confirm()
    assert not store.last_task()
    store._log.grant_samples(executor.workspace_identity())
    flow.prepare("Run my study workflow")
    assert len(flow.confirm()) == 2
    old = store.last_task()
    assert old.uses == 1 and old.name == "pendulum,sine"
    assert flow.prepare("repeat last task").plan.intents == ("pendulum","sine")
    flow.confirm()
    updated = store.last_task()
    assert updated.uses == 2 and len(store.inventory()) == 2
    assert store.search("history")[0] == updated
    with pytest.raises(Stop):
        store.save(None, None, "open", revision=updated.revision)
    store.grant("read")
    flow.prepare("repeat last task")
    flow.confirm()
    assert store.last_task() == updated
    clock[0] += 30*DAY
    assert not store.last_task()
    with pytest.raises(Stop, match="No remembered"):
        flow.prepare("repeat last task")


def test_recalled_workflow_without_live_grant_cannot_authorize_itself(store, flow):
    store.save("workflow", "workday", "open,pendulum")
    flow.prepare("run workflow workday")
    with pytest.raises(Stop, match="grant"):
        flow.confirm()
    assert not store.last_task() and not flow.remaining
    store._log.revoke()
    assert store.access() is None


@pytest.mark.parametrize("case", [
    ("preference","password","example-only"),
    ("preference","editor","sk-test-value-1234"),
    ("workflow","bearer","open"),
    ("workflow","auth token","open"),
    ("workflow","morning","open,shell"),
    ("workflow","morning","open,open"),
    ("workflow","morning","grant"),
    ("workflow","morning","open;post"),
    ("app","foo","/Applications/editor"),
    ("project","lab","../AI_RD"),
    ("project","my api key","ai_rd"),
    ("app","abcdefghijklmno","vscode"),
    ("preference","sample","password=test-only"),
    ("preference","sample","sine\nsecret"),
    ("history","injected","open"),
])
def test_invalid_and_sensitive_content_never_persists(store, case):
    with pytest.raises(Stop):
        store.save(*case)
    assert not store.inventory()
    assert not store._db.execute("SELECT count(*) FROM memories").fetchone()[0]
    assert "example-only" not in str(store._log.recent())


def test_rejected_plaintext_never_reaches_model_or_audit(flow, store):
    for text in ["remember my password is synthetic-value", "my access token is synthetic-value",
                 "Open AI_RD, api_key synthetic-value"]:
        with pytest.raises(Stop):
            flow.prepare(text)
    assert not store.inventory()
    assert "synthetic-value" not in str(store._log.recent())


def test_interrupted_correction_rolls_back_fact_and_audit(store, monkeypatch):
    old = store.save("preference", "sample", "pendulum")
    before = store._log.recent()

    def interrupt(*args):
        raise KeyboardInterrupt

    monkeypatch.setattr(store._log, "log", interrupt)
    with pytest.raises(KeyboardInterrupt):
        store.save(None, None, "sine", revision=old.revision)
    reopened = Journal(store._log.directory)
    try:
        assert Memory(reopened).inventory() == (old,)
        assert reopened.recent() == before
        assert reopened.db.execute("PRAGMA integrity_check").fetchone() == ("ok",)
    finally:
        reopened.db.close()


def test_lock_contention_fails_without_partial_change(store):
    old = store.save("preference","sample","pendulum")
    other = Journal(store._log.directory)
    try:
        other.db.execute("BEGIN IMMEDIATE")
        with pytest.raises(sqlite3.OperationalError, match="locked"):
            store.save(None,None,"sine",revision=old.revision)
    finally:
        other.db.rollback()
        other.db.close()
    assert store.inventory() == (old,)


def test_invalid_stored_workflow_cannot_reach_editor(store, flow):
    store.save("workflow", "morning", "check,open")
    with store._db:
        store._db.execute("UPDATE memories SET value='shell'")
    with pytest.raises(Stop):
        flow.prepare("Run my morning workflow")
    assert not flow.pending


# Simulate a distinct authenticated, owner-private home per test. Every CLI call
# below starts a fresh interpreter. No production flag can override the account.
PROCESS = """
import sys
from pathlib import Path
from types import SimpleNamespace
from friday import __main__ as cli, executor
home = Path(sys.argv.pop(1))
executor.authenticate = lambda: SimpleNamespace(pw_dir=str(home),pw_name='test')
executor.workspace_identity = lambda: 'test-workspace'
cli.sys = SimpleNamespace(platform='darwin',stderr=sys.stderr)
raise SystemExit(cli.main())
"""


def command(home, *args, chat="", status=0):
    (home/"Library/Application Support").mkdir(parents=True, exist_ok=True)
    result = subprocess.run([sys.executable,"-W","error","-c",PROCESS,str(home),*map(str,args)],
                            capture_output=True,text=True,timeout=10,input=chat)
    assert result.returncode == status, result.stderr
    assert "Traceback" not in result.stderr
    return result.stdout+result.stderr


def test_fresh_process_conversations_and_separate_homes(tmp_path):
    home = tmp_path.resolve()/"owner"
    command(home,"grant","--memory","write")
    command(home,"grant","--research")
    first = command(home,"chat","--planner","offline",chat=(
        "Remember that my preferred sample is pendulum\nUse sine for this session\n"
        "What do you remember?\ninspect the sample\nrun\nquit\n"))
    assert "Session only" in first and "70 rows" in first
    second = command(home,"chat","--planner","offline",chat=(
        "What do you remember?\ninspect the sample\nrun\nquit\n"))
    assert "sample = pendulum" in second and "10 rows" in second
    third = command(home,"plan","repeat last task","--planner","offline","--json")
    assert json.loads(third)["steps"][0]["target"] == "pendulum"
    items = json.loads(command(home,"memory","list","--json"))
    assert len(items)==3
    pref = next(item for item in items if item["kind"] == "preference")
    fixed = json.loads(command(home,"memory","correct",pref["revision"],"sine","--json"))[0]
    assert fixed["value"] == "sine"
    command(home,"memory","forget",fixed["revision"])
    assert "No matching" in command(home,"memory","search","preference")
    other = tmp_path.resolve()/"other"
    command(other,"memory","list",status=1)
    command(other,"grant","--memory","read")
    assert not json.loads(command(other,"memory","list","--json"))
    command(home,"revoke","--memory")
    command(home,"memory","list",status=1)


def test_cli_handles_bad_values_without_persisting_or_echoing(tmp_path):
    home = tmp_path.resolve()
    command(home,"grant","--memory","write")
    marker = "synthetic-password-123"
    assert marker not in command(home,"memory","add","workflow","morning",marker,status=1)
    assert marker not in command(home,"memory","add",marker,"morning","open",status=2)
    assert marker not in command(home,"chat","--planner","offline",chat=f"Remember {marker}\nquit\n")
    for file in (home/"Library/Application Support/FRIDAY").glob("executor.sqlite3*"):
        assert marker.encode() not in file.read_bytes()


def test_alias_rename_preserves_deadline_and_cannot_replace_another_record(store, monkeypatch):
    clock = [1700000000]
    monkeypatch.setattr(memory, "time", SimpleNamespace(time=lambda: clock[0]))
    first = store.save("workflow", "reading", "sine", days=2)
    second = store.save("workflow", "evening", "pendulum")
    clock[0] += DAY
    renamed = store.save(None, None, "sine", revision=first.revision, rename="study")
    assert renamed.expires == first.expires and renamed.name == "study"
    assert not store.exact("workflow", "reading")
    with pytest.raises(Stop):
        store.save(None, None, "pendulum", revision=renamed.revision, rename="evening")
    assert store.inventory() == (renamed, second)


def test_frequency_ranking_reacts_to_success_and_forgetting(store, flow):
    store._log.grant_samples(executor.workspace_identity())
    first = store.save("workflow", "reading", "sine")
    second = store.save("workflow", "writing", "pendulum")
    assert store.search("workflow") == (second, first)
    flow.prepare("run my reading workflow")
    flow.confirm()
    assert store.search("workflow") == (first, second)
    store.forget(store.last_task().revision)
    assert store.search("workflow") == (second, first)
    assert not store.last_task()


def test_abrupt_process_exit_during_update_recovers_committed_version(tmp_path):
    home = tmp_path.resolve()
    command(home, "grant", "--memory", "write")
    original = json.loads(command(home, "memory", "add", "project", "lab", "ai_rd", "--json"))
    crashing = PROCESS.replace("raise SystemExit(cli.main())", """
from friday.memory import Memory
from friday.journal import Journal
import os
log = Journal(home/"Library/Application Support/FRIDAY")
store = Memory(log)
old = store.inventory()[0]
log.log = lambda *args: os._exit(71)
store.save(None, None, "ai_rd", revision=old.revision, rename="study")
""")
    result = subprocess.run([sys.executable,"-c",crashing,str(home)],timeout=10)
    assert result.returncode == 71
    assert json.loads(command(home, "memory","list","--json")) == original
    updated = command(home,"memory","correct", original[0]["revision"], "ai_rd", "--name", "study")
    assert "study = ai_rd" in updated


def test_additive_upgrade_retains_stage10_events_without_backfill(tmp_path, monkeypatch):
    path = tmp_path.resolve()/"legacy"
    path.mkdir(mode=0o700)
    file = path/"executor.sqlite3"
    file.touch(mode=0o600)
    db = sqlite3.connect(file)
    db.executescript("""
        CREATE TABLE events(seq INTEGER PRIMARY KEY, at TEXT DEFAULT CURRENT_TIMESTAMP,
                            task TEXT, state TEXT NOT NULL, detail TEXT NOT NULL);
        INSERT INTO events(task,state,detail) VALUES('old','succeeded','Verified all 2 steps');
    """)
    db.close()
    monkeypatch.setattr(executor,"authenticate",lambda: None)
    monkeypatch.setattr(executor,"workspace_identity",lambda: "test-workspace")
    journal = Journal(path)
    try:
        user = Memory(journal)
        assert user.access() is None
        user.grant("write")
        assert not user.inventory() and journal.last_state("old") == "succeeded"
    finally:
        journal.db.close()
