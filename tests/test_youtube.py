"""Offline Stage 13 tests. No user profile, network access, microphone or real playback."""

from contextlib import contextmanager
from dataclasses import replace
from types import SimpleNamespace

import pytest

pytest.importorskip("fcntl")
from friday import chrome, executor, planning, voice, workflow, youtube
from friday.journal import Journal, Stop
from friday.planning import TECHNO, Plan

REQUEST = "Find Techno Gamerz's latest YouTube video and play it."
VIDEO = "aBC123xyz_0"
WATCH = "/watch?v=" + VIDEO


@pytest.fixture
def flow(monkeypatch, tmp_path):
    monkeypatch.setattr(executor, "authenticate", lambda: None)
    monkeypatch.setattr(executor, "workspace_identity", lambda: "root")
    journal = Journal(tmp_path.resolve() / "private")
    try:
        yield workflow.Workflow(executor.Executor(journal, None))
    finally:
        journal.db.close()


@pytest.fixture
def terminal(monkeypatch):
    tty = SimpleNamespace(isatty=lambda: True)
    monkeypatch.setattr(workflow, "sys", SimpleNamespace(stdin=tty, stdout=tty))


@pytest.mark.parametrize("request_text,expected", [
    (REQUEST, TECHNO), ("Play Techno Gamerz’s latest video", TECHNO),
    ("play the latest YouTube video by @Example.Channel", "@example.channel"),
    ("Please play the latest video from @Example_123!", "@example_123"),
    ("Friday, play @Some-Handle's latest video.", "@some-handle"),
])
def test_pure_local_preview(flow, request_text, expected, monkeypatch):
    def fail(*a, **kw):
        pytest.fail("Planning attempted an external effect")

    monkeypatch.setattr(chrome, "browser", fail)
    flow.model = SimpleNamespace(propose=fail)
    preview = flow.prepare(request_text, preview_only=True)
    assert preview.plan.report() == [
        dict(id=1, tool="youtube.play_latest", target=expected, depends_on=())]
    assert preview.source == "offline" and not flow.pending
    with pytest.raises(Stop):
        planning.validate_reply(("youtube",))


@pytest.mark.parametrize("text", [
    "play the latest video", "play a YouTube video from cats or dogs",
    "play the latest video from @abc or @def", REQUEST + " and then delete files",
    "Play the latest video from @abc?next=evil", "play the latest video from https://example.org",
    "play the latest video from @a/b", "open youtube", "log in to YouTube", "join Discord",
    "don't play Techno Gamerz's latest video", "play the latest video from @bad..id",
    "play Techno Gamers latest video", "play the latest video from @abc\nrun",
])
def test_no_broad_requests(flow, text):
    with pytest.raises(Stop):
        flow.prepare(text)
    assert not flow.pending


@pytest.mark.parametrize("name", ["abc", "@a", "@abc/", "@abc?url", "@-abc", "@abc@123",
                                  "@abc%2F", "@bad handle", "@例子abc", "@a..b", "@abc_", None])
def test_invalid_grants_and_forged_plans(flow, name):
    with pytest.raises(Stop):
        flow.log.grant_youtube("root", name)
    with pytest.raises(Stop):
        Plan(("youtube",), name).steps()
    assert not flow.log.youtube_permission()


@pytest.mark.parametrize("grant", [None, "different", "replaced", "revoked", "foreign"])
def test_exact_grant_at_dispatch(flow, terminal, monkeypatch, grant):
    monkeypatch.setattr(youtube, "play", lambda *a: pytest.fail("Unauthorized browser"))
    flow.log.grant("root")
    if grant:
        flow.log.grant_youtube("different" if grant == "foreign" else "root",
                               "@other" if grant == "different" else TECHNO)
    flow.prepare(REQUEST)
    if grant == "replaced":
        flow.log.grant_youtube("root", TECHNO)
    if grant == "revoked":
        flow.log.revoke_youtube()
    with pytest.raises(Stop):
        flow.confirm(keyboard=True)
    assert not flow.remaining and flow.log.permission()


def test_tty_and_keyboard_approval_required(flow, monkeypatch, terminal):
    flow.log.grant_youtube("root", TECHNO)
    flow.prepare(REQUEST)
    with pytest.raises(Stop, match="interactive"):
        flow.confirm()
    monkeypatch.setattr(workflow, "sys", SimpleNamespace(stdin=SimpleNamespace(isatty=lambda: False)))
    flow.prepare(REQUEST)
    with pytest.raises(Stop, match="interactive"):
        flow.confirm(keyboard=True)


def test_rewritten_plan_stopped(flow, terminal):
    flow.log.grant_youtube("root", TECHNO)
    original = flow.prepare(REQUEST)
    flow.pending = replace(original, plan=Plan(("youtube",), "@other"))
    with pytest.raises(Stop, match="differs"):
        flow.confirm(keyboard=True)
    with pytest.raises(Stop):
        Plan(("youtube", "check"), TECHNO).steps()


def test_voice_and_chat_preview_and_verified_evidence(flow, terminal, capsys, monkeypatch):
    flow.log.grant_youtube("root", TECHNO)
    args = SimpleNamespace(silent=True)
    voice.preview(args, flow, REQUEST)
    assert TECHNO in capsys.readouterr().out
    task = flow.pending.task

    def play(directory, handle, guard, timeout, verified):
        assert handle == TECHNO and directory == flow.log.directory
        guard()
        verified("Test frame progression")
        return "Verified playback ended"

    monkeypatch.setattr(youtube, "play", play)
    assert flow.confirm(keyboard=True) == ("Verified playback ended",)
    assert flow.log.last_state(task) == "succeeded"
    assert "Test frame progression" in str(flow.log.recent())
    assert not flow.log.db.execute("SELECT * FROM memories").fetchall()


@pytest.mark.parametrize("operation", ["revoke", "cancel", "all"])
def test_control_changes_during_browser_session(flow, monkeypatch, terminal, operation):
    flow.log.grant_youtube("root", TECHNO)
    task = flow.prepare(REQUEST).task

    def play(directory, handle, guard, timeout, verified):
        guard()
        other = Journal(directory)
        try:
            if operation == "cancel":
                other.cancel(task)
            elif operation == "revoke":
                other.revoke_youtube()
            else:
                other.revoke()
        finally:
            other.db.close()
        guard()
        pytest.fail("Session continued")

    monkeypatch.setattr(youtube, "play", play)
    with pytest.raises(Stop):
        flow.confirm(keyboard=True)
    assert flow.log.last_state(task) == ("canceled" if operation == "cancel" else "revoked")
    assert not flow.log.db.execute("SELECT * FROM active").fetchall()
    assert "succeeded" not in str(flow.log.recent())


def grid(*items):
    return dict(header=["Techno Gamerz", "@TechnoGamerzOfficial"],
                canonical=youtube.BASE + "/channel/" + youtube.OFFICIAL_ID,
                latest=True, items=list(items))


def card(link=WATCH, labels="1:03:09\nGame\n2 days ago"):
    return [link, "Game", labels]


def test_exact_channel_among_lookalikes_and_ordered_uploads():
    youtube.choose_channel([["/@TechnoGamerz", "TechnoGamerz"],
                            ["/@TechnoGamerzOfficial", "Techno Gamerz"]], TECHNO)
    listing = grid(card("/shorts/abc"), card("https://example.org" + WATCH),
                   card(labels="12:00\nMembers only\n1 day ago"), card("/watch?v=xyz"),
                   card(labels="Scheduled"), card(labels="3:33\nStreamed 1 day ago"),
                   card(WATCH + "&pp=untrusted"), card("/watch?v=abcdefghijk"))
    assert youtube.latest(listing, TECHNO) == VIDEO


@pytest.mark.parametrize("rows", [[], [["/@Other", "Techno Gamerz"]],
    [["/"+TECHNO, "Techno Gamerz"]]*2, [["/"+TECHNO, "Wrong channel"]]])
def test_ambiguous_or_incorrect_search(rows):
    with pytest.raises(Stop):
        youtube.choose_channel(rows, TECHNO)


@pytest.mark.parametrize("changes", [dict(header=["@different"]), dict(canonical="wrong"),
    dict(latest=False), dict(items=[]), dict(items=[card(labels="Live now")])])
def test_no_fallback_to_unknown_grid(changes):
    with pytest.raises(Stop):
        youtube.latest(grid(card()) | changes, TECHNO)


@pytest.mark.parametrize("url", ["file:///tmp/a", "http://www.youtube.com" + WATCH,
    "https://www.youtube.com.example.org" + WATCH, youtube.BASE + WATCH + "&list=bad",
    youtube.BASE + "/feed/history", "javascript:alert(1)", youtube.BASE + "/@abc/../videos"])
def test_no_unapproved_navigation(url):
    with pytest.raises(Stop):
        chrome.Page.navigate(None, url)
    assert not chrome.same_document(url, youtube.BASE + WATCH)


def test_only_approved_theme_refresh():
    assert chrome.same_document(WATCH + "&themeRefresh=1", WATCH)
    assert not chrome.same_document(WATCH + "&themeRefresh=2", WATCH)
    assert not chrome.same_document(WATCH + "&themeRefresh=1&next=bad", WATCH)


def state(**changes):
    return dict(path=WATCH, owner="/"+TECHNO, id=VIDEO, paused=False, ready=4, visible=True,
                frames=3, time=0.1, ended=False, ad=False, failed=False) | changes


class FakePage:
    def __init__(self, *states):
        self.states = list(states)
        self.urls, self.plays = [], 0

    def navigate(self, url):
        self.urls.append(url)

    def guard(self):
        if not self.states:
            raise Stop("timed_out", "No evidence")

    def evaluate(self, code, *, gesture=False):
        if code == youtube.SEARCH:
            return [["/"+TECHNO, "Techno Gamerz"]]
        if code == youtube.GRID:
            return grid(card(WATCH+"&pp=ignored"))
        if code == youtube.PLAYER:
            return self.states.pop(0)
        assert gesture and code.startswith(youtube.PLAY)
        self.plays += 1
        return True


def test_verified_playback_requires_identity_time_and_frames(monkeypatch):
    monkeypatch.setattr(youtube.time, "sleep", lambda _: None)
    page = FakePage(state(paused=True), state(ad=True), state(), state(time=1.15, frames=30))
    video = youtube.find_video(page, TECHNO)
    first, last = youtube.verify(page, TECHNO, video)
    assert first["frames"] == 3 and last["frames"] == 30 and page.plays == 1
    assert page.urls[-1] == youtube.BASE + WATCH
    assert all(chrome.DESTINATION.fullmatch(u) for u in page.urls)
    assert "ignored" not in str(page.urls)


@pytest.mark.parametrize("bad", [dict(paused=True), dict(frames=3), dict(visible=False),
    dict(time=0.1), dict(owner="/@wrong"), dict(owner=None), dict(id="other"), dict(ad=True),
    dict(ready=0), dict(failed=True), dict(ended=True), dict(path="/watch?v=notreviewed")])
def test_unverified_playback_never_claims_success(monkeypatch, bad):
    monkeypatch.setattr(youtube.time, "sleep", lambda _: None)
    page = FakePage(state(), state(**(dict(time=4, frames=99) | bad)))
    with pytest.raises(Stop):
        youtube.verify(page, TECHNO, VIDEO)


def test_browser_cleanup_after_deadline(monkeypatch, tmp_path):
    closed = []

    @contextmanager
    def browser(directory, guard):
        try:
            guard()
            pytest.fail("Expired request continued")
        finally:
            closed.append(True)

    monkeypatch.setattr(chrome, "browser", browser)
    with pytest.raises(Stop) as error:
        youtube.play(tmp_path, TECHNO, lambda: None, 0, pytest.fail)
    assert error.value.state == "timed_out" and closed


def test_missing_browser(monkeypatch, tmp_path):
    monkeypatch.setattr(chrome, "APPLICATIONS", (tmp_path,))
    with pytest.raises(Stop, match="Chrome is required"):
        chrome.discover(lambda: None)


def test_browser_discovery_rejects_link(monkeypatch, tmp_path):
    root = tmp_path.resolve()
    monkeypatch.setattr(chrome, "APPLICATIONS", (root,))
    chrome_app = root / "Google Chrome.app"
    fake = root / "fake/Contents/MacOS/Google Chrome"
    fake.parent.mkdir(parents=True)
    fake.touch(mode=0o700)
    chrome_app.symlink_to(root / "fake")
    (root / "Safari.app").mkdir()
    assert list(chrome.installed()) == [("Google Chrome", chrome_app), ("Safari", root / "Safari.app")]
    with pytest.raises(Stop, match="linked"):
        chrome.discover(lambda: None)


@pytest.mark.parametrize("url,method", [(youtube.BASE + WATCH, "POST"),
                                         ("https://consent.google.com/", "GET"),
                                         (youtube.BASE + "/watch?v=another_id0", "GET")])
def test_intercepted_redirect_or_post_is_never_continued(url, method):
    event = {"method": "Fetch.requestPaused", "params": {
        "frameId": "main", "request": {"url": url, "method": method}, "requestId": "redirect"}}
    sent = []
    page = SimpleNamespace(destination=youtube.BASE+WATCH, frame="main", _receive=lambda: event,
                           _send=lambda name, payload: sent.append(name))
    with pytest.raises(Stop, match="navigation"):
        chrome.Page.call(page, "Page.navigate")
    assert sent == ["Page.navigate"]


def test_media_timeout_defaults_and_override(flow):
    assert flow.timeout == 20 and flow.media_timeout == 60
    limited = workflow.Workflow(flow.runner, timeout=4.5)
    assert limited.timeout == limited.media_timeout == 4.5


def test_grant_persists_only_in_the_owner_journal(flow, tmp_path):
    flow.log.grant_youtube("root", "@Example")
    grant = flow.log.youtube_permission()
    assert grant[:2] == ("root", "@example")
    other = Journal(tmp_path.resolve() / "another")
    second = Journal(flow.log.directory)
    try:
        assert not other.youtube_permission()
        assert second.youtube_permission() == grant
        second.revoke(samples_only=True)
        assert flow.log.youtube_permission() == grant
        second.revoke()
        assert not flow.log.youtube_permission()
    finally:
        other.db.close()
        second.db.close()


def test_watch_fails_closed_on_video_change(monkeypatch):
    monkeypatch.setattr(youtube.select, "select", lambda *a: ([], [], []))
    page = FakePage(state(), state(id="another_id0"))
    with pytest.raises(Stop, match="changed videos"):
        youtube.watch(page, TECHNO, VIDEO)


def test_watch_closes_on_end(monkeypatch):
    monkeypatch.setattr(youtube.select, "select", lambda *a: ([], [], []))
    page = FakePage(state(), state(ended=True))
    youtube.watch(page, TECHNO, VIDEO)
    assert not page.states
