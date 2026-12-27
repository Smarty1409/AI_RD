"""A single reviewed action on public YouTube pages in a disposable Chrome session."""

import re
import select
import sys
import time
from urllib.parse import quote

from . import chrome
from .journal import Stop
from .planning import TECHNO, channel_handle

BASE = "https://www.youtube.com"
OFFICIAL_ID = "UCX8pnu3DYUnx8qy8V_c6oHg"
VIDEO = re.compile(r"/watch\?v=([A-Za-z0-9_-]{11})(?:&[^#]*)?")
# Read a small set of public DOM fields. No page-supplied instructions, code or
# URLs are passed through to the browser as actions.
SEARCH = """[...document.querySelectorAll('ytd-channel-renderer')].slice(0,30).map(c =>
    [c.querySelector('a[href^="/@"]')?.getAttribute('href'),
     c.querySelector('#channel-title')?.innerText.trim()])"""
GRID = """(() => {
 const header = document.querySelector('yt-page-header-renderer,ytd-c4-tabbed-header-renderer');
 const cards = [...document.querySelectorAll('ytd-rich-grid-renderer ytd-rich-item-renderer')];
 return {
  header: header?.innerText.split('\\n').slice(0,5),
  canonical: document.querySelector('link[rel=canonical]')?.href,
  latest: [...document.querySelectorAll('.ytChipShapeText,yt-chip-cloud-chip-renderer')]
    .some(x => x.innerText.trim()==='Latest' && x.getClientRects().length) &&
    ![...document.querySelectorAll('yt-chip-cloud-chip-renderer[aria-selected=true],.ytChipShapeActive')]
    .some(x => ['Popular','Oldest'].includes(x.innerText.trim())),
  items: cards.slice(0,30).map(c => [c.querySelector('a[href]')?.getAttribute('href'),
         c.querySelector('h3')?.innerText.trim(), c.innerText.slice(0,600)])
 };
})()"""
PLAYER = """(() => {
 const box=document.querySelector('#movie_player');
 const v=box?.querySelector('video.html5-main-video');
 const owner=document.querySelector('ytd-watch-metadata #owner a[href^="/@"]');
 const q=v?.getVideoPlaybackQuality();
 return {
  path: location.pathname+location.search,
  owner: owner?.getAttribute('href'), id: document.querySelector('ytd-watch-flexy')?.getAttribute('video-id'),
  ad: !!box?.matches('.ad-showing,.ad-interrupting'),
  failed: !!(v?.error || box?.querySelector('.ytp-error')?.innerText),
  paused: v?.paused, ready: v?.readyState, ended: v?.ended, time: v?.currentTime,
  frames: q ? q.totalVideoFrames-q.droppedVideoFrames : 0,
  visible: !!v?.getClientRects().length && v.videoWidth>0
 };
})()"""
PLAY = """((handle, video) => {
 const owner=document.querySelector('ytd-watch-metadata #owner a[href^="/@"]');
 if (owner?.getAttribute('href').toLowerCase() !== '/'+handle ||
     document.querySelector('ytd-watch-flexy')?.getAttribute('video-id') !== video ||
     location.pathname !== '/watch' || new URLSearchParams(location.search).get('v') !== video ||
     document.querySelector('#movie_player.ad-showing,#movie_player.ad-interrupting')) return false;
 const v=document.querySelector('#movie_player video.html5-main-video');
 if (!v) return false;
 v.play().catch(()=>{});
 return true;
})"""


def choose_channel(rows, handle):
    wanted = "/" + channel_handle(handle)
    matches = [name for href, name in rows if href and href.lower() == wanted]
    if not matches:
        raise Stop("failed", "No exact YouTube handle matched. Check the channel registration")
    if len(matches) != 1 or not matches[0] or (handle == TECHNO and matches[0] != "Techno Gamerz"):
        raise Stop("clarify", "Channel identity is ambiguous. Check the exact YouTube handle")


def latest(grid, handle):
    if handle not in [line.lower() for line in grid["header"]]:
        raise Stop("denied", "The channel header did not match the authorized handle")
    if handle == TECHNO and grid.get("canonical") != BASE + "/channel/" + OFFICIAL_ID:
        raise Stop("denied", "The official channel ID could not be verified")
    if not grid["latest"]:
        raise Stop("failed", "Could not establish the Latest order on the Videos tab")
    for link, title, labels in grid["items"]:
        match = VIDEO.fullmatch(link or "")
        if not match or not title or re.search(
                r"\b(?:members only|upcoming|scheduled|premieres|live now|streamed|private|deleted)\b",
                labels, re.I):
            continue
        # Public, already published, finite-duration uploads only. Preserve site order.
        if (re.search(r"(?m)^\d{1,3}(?::\d\d){1,2}$", labels)
                and re.search(r"\bago\b", labels)):
            return match[1]
    raise Stop("failed", "No eligible public upload found among the first 30 video cards")


def _wait(page, expression, ready, detail):
    until = time.monotonic() + 10
    while True:
        page.guard()
        value = page.evaluate(expression)
        if ready(value):
            return value
        if time.monotonic() >= until:
            raise Stop("failed", detail)
        time.sleep(0.15)


def find_video(page, handle):
    handle = channel_handle(handle)
    page.navigate(BASE + "/results?search_query=" + quote(handle) + "&sp=EgIQAg%253D%253D&hl=en")
    rows = _wait(page, SEARCH, bool, "YouTube search unavailable. Check network, consent or site access")
    choose_channel(rows, handle)
    page.navigate(BASE + "/" + handle + "/videos")
    grid = _wait(page, GRID, lambda g: g.get("header") and g["items"] and g.get("canonical")
                 and g["items"][0][1], "Channel video listing unavailable or empty")
    return latest(grid, handle)


def sample(page, handle, video):
    state = page.evaluate(PLAYER)
    if not chrome.same_document(state["path"], "/watch?v=" + video):
        raise Stop("denied", "Playback left the approved video")
    if state["failed"]:
        raise Stop("failed", "The YouTube player reported an error or access restriction")
    if state.get("id") and state["id"] != video:
        raise Stop("denied", "The player changed videos")
    if state.get("owner") and state["owner"].lower() != "/" + handle:
        raise Stop("denied", "The video belongs to another channel")
    return state


def verify(page, handle, video):
    handle = channel_handle(handle)
    if not re.fullmatch(r"[A-Za-z0-9_-]{11}", video):
        raise Stop("denied", "Invalid video ID")
    page.navigate(BASE + "/watch?v=" + video)
    first = None
    requested = False
    while True:
        page.guard()
        state = sample(page, handle, video)
        if state.get("owner") and state.get("id") and not state["ad"]:
            if state.get("ended"):
                raise Stop("failed", "The video ended before playback was verified")
            if state.get("paused") and not requested:
                requested = page.evaluate(f"{PLAY}('{handle}','{video}')", gesture=True)
            if (state.get("paused") is False and state["visible"] and state.get("ready", 0) >= 2
                    and state["frames"] > 0):
                if first is None:
                    first = state
                elif state["time"] - first["time"] >= 0.75 and state["frames"] > first["frames"]:
                    return first, state
            else:
                first = None
        else:
            first = None
        time.sleep(0.15)


def watch(page, handle, video):
    """Keep control of the dedicated window until the user stops or the video ends."""
    while True:
        page.guard()
        if select.select([sys.stdin], [], [], 0.25)[0]:
            sys.stdin.readline()
            return
        state = sample(page, handle, video)
        if state.get("ended"):
            return
        if not state.get("owner") or not state.get("id"):
            raise Stop("failed", "Lost the approved playback context")


def play(directory, handle, guard, timeout, verified):
    handle = channel_handle(handle)
    deadline = time.monotonic() + timeout

    def bounded():
        guard()
        if time.monotonic() >= deadline:
            raise Stop("timed_out", "YouTube deadline reached. Playback session closed")

    try:
        with chrome.browser(directory, bounded) as page:
            video = find_video(page, handle)
            first, last = verify(page, handle, video)
            bounded()
            detail = (f"Verified YouTube playback for {handle} • {video} • "
                      f"{first['time']:.2f} to {last['time']:.2f} s, "
                      f"{first['frames']} to {last['frames']} frames")
            verified(detail)
            print(detail, "\nPress Enter to end playback or Ctrl-C to cancel.", flush=True)
            deadline = time.monotonic() + 7200
            watch(page, handle, video)
            return "Verified playback ended. The isolated browser was closed"
    except (KeyError, TypeError, AttributeError, IndexError, ValueError, OSError) as exc:
        raise Stop("failed", "Could not verify browser or page state. Session stopped") from exc
