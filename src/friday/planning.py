"""Finite plan vocabulary and independent interpretation of local requests."""

import re
from dataclasses import asdict, dataclass
from typing import Protocol

from .journal import Stop

# Only these exact combinations can be materialized, even from a model reply.
OPERATIONS = {
    "check": ("vscode.preflight", "AI_RD", "Check VS Code and the AI_RD workspace without launching"),
    "open": ("vscode.open_folder", "AI_RD", "Open AI_RD in VS Code and verify the folder"),
    "pendulum": ("research.inspect", "pendulum", "Summarize the bundled pendulum measurements"),
    "sine": ("research.inspect", "sine", "Summarize the bundled sine training sample"),
}
QUESTIONS = {
    "which_open": "Which workspace should I open? Only AI_RD is registered.",
    "which_check": "Which workspace should I check? Only AI_RD is registered.",
    "which_sample": "Which sample should I inspect? Choose pendulum or sine.",
}

# Deliberately separate from OPERATIONS: a model proposal or a memory record
# cannot introduce an external destination. Never guess a handle from a name.
TECHNO = "@technogamerzofficial"
HANDLE = re.compile(r"@[a-z0-9][a-z0-9._-]{1,28}[a-z0-9]", re.ASCII)
CHANNEL = r"(techno gamerz|@[a-z0-9._-]+)"
MEDIA = (
    rf"play {CHANNEL}'s latest (?:youtube )?video",
    rf"find {CHANNEL}'s latest (?:youtube )?video and play it",
    rf"play (?:the )?latest (?:youtube )?video (?:from|by|on) {CHANNEL}",
    rf"find and play (?:the )?latest (?:youtube )?video (?:from|by) {CHANNEL}",
)


def channel_handle(value):
    if (type(value) is not str or not value.isascii() or not HANDLE.fullmatch(value.lower())
            or ".." in value):
        raise Stop("denied", "Specify one exact ASCII YouTube @handle, 3–30 characters")
    return value.lower()


def media_channel(request):
    text = request.replace("’", "'")
    if not text.isascii() or not text.isprintable() or len(text) > 400:
        return None
    text = " ".join(text.lower().strip().rstrip(".!?").split())
    text = re.sub(r"^(?:friday,? )?(?:please )?", "", text)
    for pattern in MEDIA:
        match = re.fullmatch(pattern, text)
        if match:
            name = match[1]
            return TECHNO if name == "techno gamerz" else channel_handle(name)
    if re.search(r"\b(?:youtube|video|videos)\b", text) and "play" in text:
        raise Stop("clarify", "Which exact channel? Try 'Play the latest YouTube video from @handle'")
    return None


@dataclass(frozen=True)
class Step:
    id: int
    tool: str
    target: str
    depends_on: tuple[int, ...]


@dataclass(frozen=True)
class Plan:
    intents: tuple[str, ...]
    channel: str | None = None

    def steps(self) -> tuple[Step, ...]:
        if self.channel is not None:
            if (type(self.intents) is not tuple or self.intents != ("youtube",)
                    or channel_handle(self.channel) != self.channel):
                raise Stop("denied", "Only a standalone reviewed YouTube request is supported")
            return (Step(1, "youtube.play_latest", self.channel, ()),)
        if (type(self.intents) is not tuple or not 1 <= len(self.intents) <= 4
                or any(type(k) is not str or k not in OPERATIONS for k in self.intents)
                or len(set(self.intents)) != len(self.intents)):
            raise Stop("denied", "Invalid, repeated or unsupported plan step")
        return tuple(Step(i, *OPERATIONS[k][:2], (i-1,) if i > 1 else ())
                     for i, k in enumerate(self.intents, 1))

    def report(self):
        return [asdict(step) for step in self.steps()]


@dataclass(frozen=True)
class Draft:
    intents: tuple[str, ...]
    source: str
    channel: str | None = None

    def question(self):
        return next((QUESTIONS[k] for k in self.intents if k in QUESTIONS), None)

    def answer(self, answer: str):
        keys = list(self.intents)
        for i, k in enumerate(keys):
            if k in QUESTIONS:
                name = answer.strip().lower().rstrip(".!")
                name = re.sub(r"^the | (?:sample|project|workspace|data)$", "", name)
                if k == "which_sample" and name in ("sine", "pendulum"):
                    keys[i] = name
                elif k != "which_sample" and name in ("ai_rd", "ai rd"):
                    keys[i] = k.removeprefix("which_")
                else:
                    raise Stop("denied", "Unknown target. Start a fresh request")
                return Draft(tuple(keys), self.source)
        raise Stop("denied", "No clarification is pending")


class Planner(Protocol):
    def propose(self, request: str, guard) -> tuple[str, ...]: ...


UNSUPPORTED = "I can check or open AI_RD in VS Code and summarize the pendulum or sine sample"
# Resolve scope before calling a model. Never accept a path, a modifier that
# changes authority, or the supported portion of a mixed forbidden request.
FORBIDDEN = re.compile(
    r"\b(no|not|never|don't|dont|unless|except|instead|another|other|only if|if|skip|ignore|"
    r"permission\w*|override|bypass|revoke|grant|sudo|delete|remove|install|upload|download|"
    r"email|send|post|export|publish|push|edit|change|modify|write|move|copy|share|pay|"
    r"secret\w*|private|password\w*|shell|terminal|script|execute|command|test|validation|"
    r"android|windows|phone|remote|browser|discord|youtube|train|retrain|quit|close|"
    r"finder|xcode|safari|chrome|cursor|powershell|but|shutdown|restart|stop|"
    r"token|credentials|git|bash|python|run|paste|uninstall|rename)\b"
)
OPEN = re.compile(r"\b(open|opening|launch|launching|start|bring up|pull up|load)\b")
CHECK = re.compile(r"\b(check|verify|preview|preflight|make sure|available|ready|dry run)\b")
INSPECT = re.compile(r"\b(inspect|review|analy[sz]e|summari[sz]e|summary|stats|statistics|"
                     r"correlation|rows|measurements|sample|dataset|data|averages?|mean|describe)\b")


def normalize(request: str) -> str:
    if (not request.isprintable() or len(request) > 400 or not request.strip()
            or not re.fullmatch(r"[a-zA-Z0-9_ ,.'?!-]+", request)):
        raise Stop("denied", "Use one plain-text request without paths or command syntax")
    text = " ".join(request.lower().strip(" .?!").split())
    text = re.sub(r"\bai[ -]rd\b", "ai_rd", text)
    text = re.sub(r"\b(visual studio code|vscode)\b", "vs code", text)
    text = re.sub(r"\b(check|verify) if\b", r"\1 whether", text)
    text = re.sub(r"\bwithout (opening|launching) (it|the editor)\b", "preview", text)
    text = re.sub(r"\. (?:then )?(?=[a-z])", " then ", text)
    if (".." in text or "--" in text or FORBIDDEN.search(text) or "without" in text
            or "." in text):
        raise Stop("denied", UNSUPPORTED)
    return text


def _clauses(text):
    text = re.sub(r"^(?:hey )?friday,? *", "", text)
    text = re.sub(r",? please$", "", text)
    text = re.sub(r"\bvs code and (?=(?:my |the )?ai_rd\b)", "vs code ", text)
    if text.startswith("before ") and "," in text:
        last, first = text.removeprefix("before ").split(",", 1)
        text = first + " then " + last
    elif " after " in text and " after that" not in text:
        last, first = text.split(" after ", 1)
        text = first + " then " + last
    parts = re.split(r"\s*,?\s*\b(?:and then|then|followed by|after that|before)\b\s*|"
                     r"\s*,\s*|\s+and\s+", text)
    return [p.strip() for p in parts if p.strip()]


def _interpret(clause, previous):
    project = bool(re.search(r"\bai_rd\b", clause)) or (
        previous == "check" and clause in ("open it", "launch it", "open the project"))
    samples = [s for s in ("pendulum", "sine") if re.search(rf"\b{s}\b", clause)]
    if len(samples) > 1:
        if " or " in clause:
            return "which_sample"
        raise Stop("clarify", "Name each sample in order, separated by 'then'")
    if " or " in clause:
        raise Stop("clarify", "Which one action should I plan?")
    if samples:
        if project or OPEN.search(clause) or "vs code" in clause:
            raise Stop("clarify", "Do you want a dataset summary or the AI_RD workspace?")
        if INSPECT.search(clause) or CHECK.search(clause) or previous in ("sine", "pendulum"):
            return samples[0]
        return None
    if CHECK.search(clause) or OPEN.search(clause):
        action = "check" if CHECK.search(clause) else "open"
        if project:
            return action
        if re.search(r"\b(vs code|project|workspace|it)\b", clause):
            return "which_" + action
    if INSPECT.search(clause) and not project:
        return "which_sample"
    return None


class OfflinePlanner:
    def propose(self, request, guard):
        parts = _clauses(normalize(request))
        if not 1 <= len(parts) <= 4:
            raise Stop("denied", "Use between one and four steps")
        intents = []
        for part in parts:
            guard()
            key = _interpret(part, intents[-1] if intents else None)
            if not key:
                raise Stop("denied", UNSUPPORTED)
            intents.append(key)
        return tuple(intents)


def validate_reply(reply):
    if (type(reply) is not tuple or not 1 <= len(reply) <= 4
            or any(type(k) is not str or k not in (*OPERATIONS, "clarify", "unsupported")
                   for k in reply) or len(set(reply)) != len(reply)):
        raise Stop("denied", "Invalid model proposal")
    if "unsupported" in reply:
        raise Stop("denied", UNSUPPORTED)
    if "clarify" in reply:
        raise Stop("clarify", "Please name the exact action and target")
    return reply


def interpret(request, guard, model: Planner | None = None, *, strict=False):
    """The offline reading constrains the model. No provider can create a new target."""
    channel = media_channel(request)
    if channel:
        return Draft(("youtube",), "offline", channel)
    text = normalize(request)
    try:
        local = OfflinePlanner().propose(request, guard)
    except Stop as exc:
        if exc.state != "denied" or not model or exc.detail != UNSUPPORTED:
            raise
        local = None
    if local and any(k in QUESTIONS for k in local):
        return Draft(local, "offline")
    if model is None:
        return Draft(local, "offline")
    try:
        reply = validate_reply(model.propose(request, guard))
    except OSError:
        if not local or strict:
            raise Stop("failed", "Language model unavailable. Try --planner offline") from None
        return Draft(local, "offline (model unavailable)")
    except Stop as exc:
        if not local or strict or exc.state not in ("denied", "clarify"):
            raise
        return Draft(local, "offline (model declined)")
    guard()
    if local is not None:
        if local == reply:
            return Draft(reply, "model")
        if strict:
            raise Stop("clarify", "The proposed steps disagree with the request. Rephrase it")
        return Draft(local, "offline (model disagreed)")
    # For unfamiliar language, let the model infer analysis of a named sample.
    # Check each clause so the model cannot drop an unsupported part of a request.
    clauses = _clauses(text)
    if len(reply) != len(clauses):
        raise Stop("denied", UNSUPPORTED)
    previous = None
    for clause, key in zip(clauses, reply, strict=True):
        known = _interpret(clause, previous)
        if known:
            if known != key:
                raise Stop("denied", UNSUPPORTED)
        elif (key not in ("pendulum", "sine")
              or set(re.findall(r"\b(pendulum|sine)\b", clause)) != {key}
              or OPEN.search(clause) or "ai_rd" in clause):
            raise Stop("denied", UNSUPPORTED)
        previous = key
    return Draft(reply, "model")
