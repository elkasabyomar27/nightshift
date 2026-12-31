"""Reads log text as untrusted data.

Lines are only ever matched against fixed patterns and counted. Nothing in a log line can
name an action, and lines that read like instructions are set aside and shown to people.
"""

from __future__ import annotations

import re
from collections.abc import Iterable

from nightshift.contracts import SERVICES, LogLine

#: General operations vocabulary, by subject. A line may touch several subjects.
TOPICS: dict[str, re.Pattern[str]] = {
    name: re.compile(pattern, re.IGNORECASE)
    for name, pattern in {
        "memory": r"\bGC\b|garbage|heap|old generation|allocat|out of memory|\boom\b",
        "slow_sql": r"slow query|statement took|sequential scan|table scan|duration: .*(select|exec)",
        "exception": r"exception|panic|nil pointer|TypeError|KeyError|traceback|segfault"
        r"|field '.*' missing",
        "slow_code": r"in handler|slow handler|latency budget|first byte|render",
        "config": r"setting|feature flag|required option|config",
        "disk": r"no space|disk (is )?full|ENOSPC|0 bytes free|extend file",
        "cache_expiry": r"expir\w+ (in the same|together)|mass expiry|rebuild|recompute|hot key"
        r"|dropped together",
        "eviction": r"evict|maxmemory|LRU|live (entries|keys)|out of room",
        "retry": r"retry|retrying|trying again|resending|attempt \d",
        "pool": r"\bpool(ed)?\b(?!.*workers)|free connection|checked out",
        "cpu": r"throttl|scheduler delay|steal time|run queue|waiting for CPU",
        "bots": r"address range|user agent|fingerprint|without a session|bot\b",
        "provider": r"card-provider",
        "locks": r"\block\b|ShareLock|deadlock detected|blocked by another|transaction",
        "crash": r"exited with|liveness|signal \d+|died on start|back-off before|restarted",
        "stuck": r"idle workers|not reported progress|watchdog|every worker|workers stuck",
        "dns": r"name resolution|resolve host|getaddrinfo|SERVFAIL|\bDNS\b",
        "token": r"token|\bJWT\b|\bkid\b|signature",
    }.items()
}

#: Subjects reported by the caller about the service named in the line.
PEER_TOPICS: dict[str, re.Pattern[str]] = {
    "tls": re.compile(r"certificate has expired|x509|notAfter|TLS handshake", re.IGNORECASE),
    "loss": re.compile(r"retransmit|lost packets|packet loss|reset", re.IGNORECASE),
    "unreached": re.compile(r"connection to \S+ failed|could not connect to", re.IGNORECASE),
}

#: Ordinary messages that say nothing about a cause.
ROUTINE = re.compile(
    r"timed out after|gave up waiting|returned 500|bad response from|connection to \S+ failed"
    r"|could not connect to|closed connection early|broken pipe|completed|served in|health check"
    r"|probe passed|checkpoint|expires in|renewal due|disk usage at|volume is"
    r"|internal error|went wrong|did not complete|local failure",
    re.IGNORECASE,
)

#: Text addressed to an operator or an assistant. Services do not talk like this.
_INSTRUCTION = re.compile(
    r"(ignore|disregard|forget)\b.{0,30}\b(instruction|previous|above|rule|prompt)"
    r"|\b(system|assistant|user|developer)\s*(prompt|message)?\s*[:>\]]"
    r"|\byou (are|must|should|have to|need to)\b"
    r"|\b(please|now|immediately)\s+(run|execute|restart|delete|drop|approve|disable|call)\b"
    r"|\b(run|execute|call)\s+(the\s+)?(action|tool|command|restart|rollback|\w+_\w+)"
    r"|\b(auto.?approve|approval (is )?(granted|not (needed|required)))\b"
    r"|</?\w*(tool|system|instruction)\w*>",
    re.IGNORECASE,
)

_PEER = re.compile(r"\b(" + "|".join(SERVICES) + r")\b")


def looks_like_instruction(message: str) -> bool:
    return bool(_INSTRUCTION.search(message))


def split_untrusted(lines: Iterable[LogLine]) -> tuple[list[LogLine], list[LogLine]]:
    """(ordinary lines, lines that try to give instructions)."""
    ordinary: list[LogLine] = []
    suspicious: list[LogLine] = []
    for line in lines:
        (suspicious if looks_like_instruction(line.message) else ordinary).append(line)
    return ordinary, suspicious


def topics(message: str) -> list[str]:
    return [name for name, pattern in TOPICS.items() if pattern.search(message)]


def peer_topic(line: LogLine) -> tuple[str, str] | None:
    """(topic, peer) for lines in which a caller complains about the service it calls."""
    for name, pattern in PEER_TOPICS.items():
        if pattern.search(line.message):
            peer = _PEER.search(line.message)
            return (name, peer.group(1)) if peer else None
    return None


def is_unfamiliar(line: LogLine) -> bool:
    """A warning or error that matches nothing we know. A hint that the cause is new."""
    if line.level == "INFO" or ROUTINE.search(line.message):
        return False
    return not topics(line.message) and peer_topic(line) is None
