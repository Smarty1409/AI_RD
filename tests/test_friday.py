"""Stage 9 authorization, cancellation, durable task state and VS Code evidence."""

import json
import os
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

pytest.importorskip("fcntl")
from friday import executor, vscode
from friday.executor import Action, Executor, authorize, parse, workspace_identity
from friday.journal import Journal, Stop
from friday.vscode import VSCode, verified

COMMAND = "FRIDAY, open VS Code and my AI_RD project."


@pytest.fixture
def root(tmp_path, monkeypatch):
    project = tmp_path.resolve() / "AI_RD"
    project.mkdir(mode=0o755)
    (project / "src/ai_rd").mkdir(parents=True)
    (project / "src/ai_rd/neural.py").touch()
    (project / "pyproject.toml").touch()
    monkeypatch.setattr(executor, "ROOT", project)
    return project


@pytest.fixture
def journal(tmp_path):
    store = Journal(tmp_path.resolve() / "private")
    try:
        yield store
    finally:
        store.db.close()


@pytest.fixture
def runner(root, journal, monkeypatch):
    monkeypatch.setattr(executor, "authenticate", lambda: None)
    journal.grant(workspace_identity())
    calls = []

    def verify(path, guard):
        calls.append(("verify", path))
        return True

    editor = SimpleNamespace(
        preflight=lambda guard: calls.append("preflight"),
        launch=lambda path, guard: calls.append(("launch", path)),
        verify=verify, calls=calls,
    )
    return Executor(journal, editor)


def events(store):
    return [state for _, _, state, _ in store.recent()]


@pytest.mark.parametrize("uid,euid,owner,allowed", [
    (501, 501, 501, True), (501, 502, 501, False), (501, 501, 502, False), (0, 0, 0, False),
])
def test_local_authentication_uses_kernel_identity(monkeypatch, uid, euid, owner, allowed):
    monkeypatch.setattr(executor, "sys", SimpleNamespace(platform="darwin"))
    monkeypatch.setattr(executor, "os", SimpleNamespace(
        getuid=lambda: uid, geteuid=lambda: euid, stat=lambda p: SimpleNamespace(st_uid=owner)))
    monkeypatch.setattr(executor, "pwd", SimpleNamespace(getpwuid=lambda x: x))
    if allowed:
        assert executor.authenticate() == uid
    else:
        with pytest.raises(Stop, match="console owner"):
            executor.authenticate()


@pytest.mark.parametrize("request_text", [
    COMMAND, "Open AI_RD in VS Code", "Open VS Code and the AI_RD workspace!",
    "open my ai_rd project in vs code.", "FRIDAY open VS Code and my AI_RD project",
])
def test_deterministic_offline_forms(root, request_text):
    assert parse(request_text) == Action(executor.TOOL, root)


@pytest.mark.parametrize("text", [
    "Open VS Code", "Open the project", "Open Foo and AI_RD in VS Code",
    "Open AI_RD or another folder in VS Code", "Open /private/other in VS Code",
    "Open AI_RD in VS Code; echo secret", "Open AI_RD in VS Code\nrevoke",
    "Open AI_RD in VS Code --install-extension abc", "", "X"*180,
])
def test_ambiguous_or_unauthorized_commands_are_redacted_and_never_launched(runner, text):
    with pytest.raises(Stop) as exc:
        runner.run(text)
    assert exc.value.state == "denied" and not runner.editor.calls
    assert events(runner.journal)[-1] == "denied"
    assert "secret" not in str(runner.journal.recent())


def test_independent_policy_rejects_forged_action_even_from_parser(runner, root, monkeypatch):
    alias = root.parent / "linked"
    alias.symlink_to(root)
    for proposal in (Action("shell", root), Action(executor.TOOL, root.parent),
                     Action(executor.TOOL, root/".."/"AI_RD"), Action(executor.TOOL, alias),
                     Action(executor.TOOL, Path("AI_RD")), None):
        monkeypatch.setattr(executor, "parse", lambda _: proposal)
        with pytest.raises(Stop, match="Only the registered"):
            runner.run(COMMAND)
    assert not runner.editor.calls


def test_no_grant_and_stale_workspace_identity(root, journal):
    action = parse(COMMAND)
    with pytest.raises(Stop, match="grant"):
        authorize(action, journal.permission())
    journal.grant(workspace_identity())
    root.rename(root.parent/"moved")
    root.mkdir()
    (root/"src/ai_rd").mkdir(parents=True)
    (root/"src/ai_rd/neural.py").touch()
    (root/"pyproject.toml").touch()
    with pytest.raises(Stop, match="grant"):
        authorize(action, journal.permission())
    root.chmod(0o777)
    with pytest.raises(Stop, match="owner-controlled"):
        workspace_identity()


def test_private_db_and_symlink_defenses(tmp_path):
    directory = tmp_path.resolve()/"state"
    directory.mkdir(mode=0o700)
    directory.chmod(0o755)
    with pytest.raises(Stop, match="private"):
        Journal(directory)
    directory.chmod(0o700)
    other = tmp_path/"other"
    other.write_text("intact")
    (directory/"executor.sqlite3").symlink_to(other)
    with pytest.raises(OSError):
        Journal(directory)
    assert other.read_text() == "intact"


def test_dry_run_and_verified_run(runner, root):
    assert runner.run(COMMAND, dry_run=True)[0] == "dry_run"
    assert runner.editor.calls == ["preflight"]
    assert runner.run(COMMAND)[0] == "succeeded"
    assert runner.editor.calls[1:] == ["preflight", ("launch", root), ("verify", root)]
    assert events(runner.journal) == ["granted", "checking", "dry_run", "checking",
                                      "dispatching", "verifying", "succeeded"]
    assert str(root) not in str(runner.journal.recent())


@pytest.mark.parametrize("value", [None, False, "success", 1])
def test_launch_result_cannot_substitute_for_verification(runner, value):
    runner.editor.verify = lambda *args: value
    with pytest.raises(Stop, match="unverified"):
        runner.run(COMMAND)
    assert events(runner.journal)[-1] == "unknown"


@pytest.mark.parametrize("phase", ["preflight", "launch", "verify"])
def test_interruption_at_each_phase(runner, phase):
    def interrupt(*args):
        raise KeyboardInterrupt

    setattr(runner.editor, phase, interrupt)
    with pytest.raises(Stop) as exc:
        runner.run(COMMAND)
    assert exc.value.state == "canceled"
    assert ("unverified" in exc.value.detail) == (phase != "preflight")
    assert events(runner.journal)[-1] == "canceled"


def test_cancel_from_another_connection_before_launch(runner):
    tasks = []

    def cancel(guard):
        other = Journal(runner.journal.directory)
        try:
            with pytest.raises(Stop):
                other.cancel("not-the-id")
            other.cancel(tasks[0])
            assert events(other)[-1] == "cancel_requested"
        finally:
            other.db.close()

    runner.editor.preflight = cancel
    with pytest.raises(Stop, match="Cancellation"):
        runner.run(COMMAND, started=tasks.append)
    assert not runner.editor.calls
    assert events(runner.journal)[-1] == "canceled"


def test_revocation_and_regrant_do_not_resurrect_a_task(runner):
    def revoke(guard):
        runner.journal.revoke()
        runner.journal.grant(workspace_identity())

    runner.editor.preflight = revoke
    with pytest.raises(Stop) as exc:
        runner.run(COMMAND)
    assert exc.value.state == "revoked" and not runner.editor.calls


def test_permission_loss_during_verification_blocks_success(runner):
    def verify(*args):
        runner.journal.revoke()
        return True

    runner.editor.verify = verify
    with pytest.raises(Stop) as exc:
        runner.run(COMMAND)
    assert exc.value.state == "revoked" and "unverified" in exc.value.detail
    with pytest.raises(Stop, match="grant"):
        runner.run(COMMAND)


def test_concurrent_launch_is_denied_and_crash_marker_never_replayed(runner):
    log = runner.journal
    with log.exclusive() as held:
        assert held
        log.start("crashed")
        with log.db:
            log.log("crashed", "dispatching", "Open AI_RD in VS Code")
        with pytest.raises(Stop, match="Another local task"):
            runner.run(COMMAND)
        assert "unknown" not in events(log)
    reopened = Journal(log.directory)
    try:
        assert events(reopened)[-1] == "unknown"
        assert events(reopened).count("unknown") == 1
        assert not runner.editor.calls
    finally:
        reopened.db.close()


@pytest.mark.parametrize("timeout", [0, -1, 121, float("inf"), float("nan")])
def test_timeout_validation(runner, timeout):
    with pytest.raises(Stop, match="Timeout"):
        runner.run(COMMAND, timeout=timeout)
    assert not runner.editor.calls


def test_timeout_during_verification_never_reports_success(runner, monkeypatch):
    clock = [0]
    monkeypatch.setattr(executor, "time", SimpleNamespace(monotonic=lambda: clock[0]))

    def late(*args):
        clock[0] += 2
        return True

    runner.editor.verify = late
    with pytest.raises(Stop) as exc:
        runner.run(COMMAND, timeout=1)
    assert exc.value.state == "timed_out" and "unverified" in exc.value.detail
    assert events(runner.journal)[-1] == "timed_out"


def test_live_process_and_workspace_must_identify_same_folder():
    root, home = Path("/Users/owner/Desktop/AI_RD"), Path("/Users/owner")
    title = "(FRIDAY [~/Desktop/AI_RD])"
    live = f"    0\t118219490218\t 52486\twindow [1] {title}\n"
    stats = f"|  Window {title}\n|    Folder (AI_RD): 3919 files\n"
    assert verified(live + stats, root, home)
    assert verified((live + stats).replace("~", str(home)), root, home)
    for invalid in (live, stats, f"Process Argv: {root}\n" + stats, live + stats.replace("AI_RD", "other"),
                    (live+stats).replace("Desktop", "Documents"), (live+stats).replace("window", "worker")):
        assert not verified(invalid, root, home)


@pytest.fixture
def editor(runner, root):
    runner.editor = VSCode(root.parent, "local", runner.journal.directory)
    return runner.editor


def test_missing_application_and_wrong_publisher(runner, editor, root, monkeypatch):
    cli = root/"fake"
    monkeypatch.setattr(vscode, "CLI", cli)
    with pytest.raises(Stop, match="missing"):
        runner.run(COMMAND)
    cli.touch(mode=0o700)
    monkeypatch.setattr(editor, "_call", lambda *args: (1, ""))
    with pytest.raises(Stop, match="signature"):
        runner.run(COMMAND)
    assert "dispatching" not in events(runner.journal)


def test_profile_tampering_does_not_change_user_files(editor):
    editor._profile(create=False)
    assert not editor.profile.exists()
    editor._profile(create=True)
    settings = editor.profile/"User/settings.json"
    assert json.loads(settings.read_text())["extensions.autoUpdate"] == "off"
    settings.write_text('{"window.title": "spoofed"}')
    with pytest.raises(Stop, match="Unexpected"):
        editor._profile(create=False)
    assert "spoofed" in settings.read_text()


@pytest.mark.parametrize("fault", ["os", "exit"])
def test_nonzero_and_os_launch_failures(runner, editor, monkeypatch, fault):
    monkeypatch.setattr(editor, "preflight", lambda guard: guard())

    def launch(argv, guard):
        assert argv[-2:] == ["--new-window", str(executor.ROOT)]
        assert "--disable-extensions" in argv and "--status" not in argv
        if fault == "os":
            raise OSError("private details")
        return 42, "private details"

    monkeypatch.setattr(editor, "_call", launch)
    with pytest.raises(Stop) as exc:
        runner.run(COMMAND)
    assert exc.value.state == "failed" and "unverified" in exc.value.detail
    assert "private details" not in str(runner.journal.recent())


def test_running_subprocess_obeys_deadline(runner, editor, monkeypatch):
    def slow(guard):
        editor._call([sys.executable, "-c", "import time; time.sleep(8)"], guard)

    monkeypatch.setattr(editor, "preflight", slow)
    start = time.monotonic()
    with pytest.raises(Stop) as exc:
        runner.run(COMMAND, timeout=0.15)
    assert exc.value.state == "timed_out"
    assert time.monotonic()-start < 3


def test_broken_profile_settings_fail_closed(editor):
    editor._profile(create=True)
    settings = editor.profile / "User/settings.json"
    settings.write_text("{" * 3000)
    with pytest.raises(Stop, match="Unreadable"):
        editor._profile(create=False)


def test_no_remote_or_shell_overrides_in_launcher_environment(root, journal, monkeypatch):
    for name in ("NODE_OPTIONS", "VSCODE_IPC_HOOK_CLI", "BASH_ENV", "PYTHONPATH"):
        monkeypatch.setenv(name, "untrusted")
    app = VSCode(root.parent, "local", journal.directory)
    assert set(app.env) == {"HOME", "USER", "PATH", "LANG"}
    assert app._command()[0] == "/Applications/Visual Studio Code.app/Contents/Resources/app/bin/code"


def test_rejected_account_cannot_read_another_journal(monkeypatch, capsys):
    from friday import __main__ as cli
    import syslog

    def denied():
        raise Stop("denied", "No console session")

    notices = []
    monkeypatch.setattr(cli, "sys", SimpleNamespace(platform="darwin", stderr=sys.stderr))
    monkeypatch.setattr(sys, "argv", ["friday", "status"])
    monkeypatch.setattr(syslog, "syslog", lambda *args: notices.append(args))
    monkeypatch.setattr(executor, "authenticate", denied)
    assert cli.main() == 1
    assert "denied" in capsys.readouterr().err
    assert len(notices) == 1


def test_local_cli_uses_separate_persistent_grant_and_audit(root, monkeypatch, capsys):
    from friday import __main__ as cli

    home = root.parent
    (home/"Library/Application Support").mkdir(parents=True)
    user = SimpleNamespace(pw_dir=str(home), pw_name="owner")
    monkeypatch.setattr(executor, "authenticate", lambda: user)
    monkeypatch.setattr(cli, "sys", SimpleNamespace(platform="darwin", stderr=sys.stderr))
    monkeypatch.setattr(cli.signal, "signal", lambda *args: None)
    monkeypatch.setattr(VSCode, "preflight", lambda self, guard: guard())

    def invoke(*args):
        monkeypatch.setattr(sys, "argv", ["friday", *args])
        return cli.main()

    assert invoke("run", COMMAND, "--dry-run") == 1
    assert invoke("grant") == 0
    assert invoke("run", COMMAND, "--dry-run") == 0
    assert invoke("cancel", "unknown") == 1
    assert invoke("revoke") == 0
    assert invoke("run", COMMAND, "--dry-run") == 1
    capsys.readouterr()
    assert invoke("status") == 0
    output = capsys.readouterr().out
    assert "inactive" in output and "dry_run" in output and "revoked" in output
    assert str(home) not in output and COMMAND not in output
