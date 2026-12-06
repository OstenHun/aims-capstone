"""Replace credential values in Notion text with a mark before anything is stored or embedded.

Readers keep the meaning of the line: only the value goes, so `POSTGRES_PASSWORD=[가림]` still says
which setting the page talks about. The rules follow the 11-25 audit of every stored excerpt: formats a
service gives its keys, and `name = value` lines whose name ends in a credential word. A bare `token`
or a sentence about tokens is left alone, since code variables and prose made most false matches.
Values without a label ("접속 비밀번호 qwer…로") are not found.
"""

import re

MARK = "[가림]"

# Formats specific enough that the whole match is the credential. ASCII boundaries, so a Korean
# particle written straight after a key ("…를 교체") still ends it.
_WHOLE = [re.compile(pattern, re.ASCII) for pattern in (
    # A key block, or its opening when the end is missing: base64 lines, real or JSON-escaped breaks.
    r"(?s)-----BEGIN (?:[A-Z]+ )*PRIVATE KEY-----(?:.*?-----END (?:[A-Z]+ )*PRIVATE KEY-----"
    r"|(?:[A-Za-z0-9+/=]|\\n|\r?\n)*)",
    r"\b(?:AKIA|ASIA)[0-9A-Z]{16}(?![A-Za-z0-9])",  # AWS access key ID
    r"\b(?:gh[pousr]_[A-Za-z0-9]{30,}|github_pat_\w{40,})",
    r"\b(?:secret_[A-Za-z0-9]{40,}|ntn_[A-Za-z0-9]{40,})",  # Notion integration
    r"\bAIza[\w-]{35}(?![\w-])",  # Google API key
    r"\bsk-(?:ant-|proj-)?[A-Za-z0-9_-]{20,}",  # OpenAI and Anthropic keys
    r"\bxox[abpr]-[\w-]{10,}",  # Slack
    r"\bhv[sbr]\.[A-Za-z0-9_-]{24,}",  # Vault and OpenBao tokens
    r"(?<![\w.])[sb]\.[A-Za-z0-9]{24}(?![\w.])",  # their older form, exactly 24 characters
    r"\bgAAAAA[\w-]{80,}",  # Keystone Fernet token
    r"\beyJ[\w-]{10,}\.eyJ[\w-]{10,}\.[\w-]{10,}",  # JWT
)]

# Formats whose label or address stays and whose `value` group goes.
_VALUE = [re.compile(pattern) for pattern in (
    r"https://(?:ptb\.|canary\.)?discord(?:app)?\.com/api/webhooks/(?P<value>\d+/[\w-]{20,})",
    r"https://hooks\.slack\.com/services/(?P<value>[\w/]{20,})",
    r"(?i)unseal[ _-]?key(?:[ _-]?\d+)?\s*[:=]\s*(?P<value>[A-Za-z0-9+/=]{30,})",
    r"(?i)(?:initial[ _-]?)?root[ _-]?token\s*[:=]\s*(?P<value>[\w.-]{16,})",
    r"(?:client-key-data|client-certificate-data)\s*:\s*(?P<value>[A-Za-z0-9+/=]{40,})",  # kubeconfig
    r"(?i)\bbearer\s+(?P<value>[A-Za-z0-9._~+/=-]{24,})",
    r"(?i)\bx-(?:subject|auth)-token\s*:\s*(?P<value>[\w-]{32,})",
    # A password inside a connection address, scheme://user:password@host, whatever the host looks
    # like (a port and query before an `@` are not a password). The scheme starts a word, so a dotted
    # name is not searched again from every dot.
    # A `+`/`-` at a line start (a diff line) may come right before the scheme.
    r"(?m)(?:(?<![A-Za-z0-9.+-])|(?<=^[+-]))[a-z][a-z0-9+.-]*://[^\s:/@\"'<>]+:(?P<value>[^\s@/?#\"'<>]{3,})(?=@)",
)]

_WORDS = (r"password|passwd|pwd|secret|secret[_-]?key|secret[_-]?access[_-]?key|access[_-]?key(?:[_-]?id)?"
          r"|api[_-]?key|apikey|client[_-]?secret|private[_-]?key[_-]?id|shared[_-]?secret")
# `name = value`, `name: value`, `"name": "value"`, and the sentence `비밀번호는 value`. A quoted value
# runs to its closing quote, spaces and all. An unquoted one stops at Korean text, so a particle
# written straight after it ("…입니다") is not part of it. `==` is a comparison, not a setting.
_ASSIGN = re.compile(
    r"(?<![\w.-])[\"']?(?P<name>[A-Za-z][\w.-]*?|비밀번호|패스워드|토큰)[\"']?[ \t]*"
    r"(?:=>|:|=(?!=)|(?<=비밀번호|패스워드)[은는])[ \t]*"
    # A quote left open runs to the end of the line.
    r"(?:\"(?P<double>(?:\\.|[^\"\\\n])+)(?:\"|(?=\n)|\Z)|'(?P<single>(?:\\.|[^'\\\n])+)(?:'|(?=\n)|\Z)"
    r"|(?P<value>[^\s\"'<>,;)}\]`가-힣]{4,}))")
# The name is a whole identifier ending in a credential word, so `fernet_token_expiry` or
# `password_validator` never match. `*_TOKEN` counts only as an upper-case setting name.
_PREFIXED = re.compile(rf"[\w.-]+[_.-](?i:{_WORDS}|pass)|[A-Z][A-Z0-9_]*_TOKEN"
                       r"|(?i:private[_-]?key[_-]?id|client[_-]?secret|secret[_-]?access[_-]?key|access[_-]?key[_-]?id)")
_BARE = re.compile(rf"(?i:{_WORDS})|비밀번호|패스워드")
_PLACEHOLDER = re.compile(
    r"(?i)^(?:\$|\{|<|\*|%|\[|\(|/|\./|~/|x{3,}|\.\.\.|…|your|example|sample|dummy|placeholder|redacted"
    r"|masked|hidden|changeme|env\b|os\.|process\.|config\.|settings\.|secretKeyRef|valueFrom)"
    r"|^(?:test|password|secret|token|null|none|true|false|string|required|optional|value)$")
# What a service format leaves after its own mark when the value ran on (`sk-…!Z9`): the rest goes too,
# but not a Markdown link that already followed a mark, `[가림](https://…)`.
_TAIL = re.compile(r"\[가림\](?:(?!\(https?:)[^\s\"'<>,;)}\]`@/:\\가-힣])+")
# A key opens a block as its own line or as the value of a setting (`private_key: "-----BEGIN …`);
# a header quoted inside a sentence does not.
_KEY_BEGIN = re.compile(r"(?m)^(?:[ \t\"']*|[^\n]*?[:=][ \t]*[\"']?)-----BEGIN (?:[A-Z]+ )*PRIVATE KEY-----")
_KEY_END = re.compile(r"-----END (?:[A-Z]+ )*PRIVATE KEY-----")


def _is_value(name, value, quoted):
    """Whether `value`, written after a credential `name`, looks like a credential and not a reference."""
    if _PLACEHOLDER.search(value) or value.lower() == name.lower() or value.endswith(":"):
        return False  # a placeholder, the name again, or a key without its value
    if not quoted and "(" in value:  # a call such as getpass()
        return False
    if re.fullmatch(r"[a-z_]+(?:\.[a-z_]+)+|[a-z_.-]*/[a-z_./-]*", value):  # settings.db_password, a path
        return False
    if _PREFIXED.fullmatch(name):
        return True
    # After a bare label, a quoted phrase of three words or more ("must be at least 8 characters") or
    # Korean words with little else ("최소8자") is a sentence; the rule below reads the ASCII part.
    if not quoted and re.search(r"[가-힣]", value) or quoted and len(value.split()) >= 3:
        return False
    spaced = " " in value.strip()
    value = re.sub(r"[^\x21-\x7e]", "", value)
    if len(value) < 4:
        return False
    # A bare `password` or `비밀번호` is also a JSON field name or a word in a sentence; a value with
    # a digit is the line that sets one, and so is a long mixed-case word after an English label
    # (`password: Abcdefgh` in a configuration file). A Korean `토큰` label needs a long, mixed value.
    digit = re.search(r"\d", value) is not None
    if name == "토큰":
        return len(value) >= 16 and digit and re.search(r"[A-Za-z]", value) is not None
    if not _BARE.fullmatch(name):
        return False
    mixed = len(value) >= 8 and not spaced and re.search(r"[a-z]", value) and re.search(r"[A-Z]", value)
    return digit or bool(mixed and name.isascii())


def _replace(match, group="value"):
    start, end = match.start(group) - match.start(), match.end(group) - match.start()
    return match.group(0)[:start] + MARK + match.group(0)[end:]


def mask(text):
    """`text` with every credential value replaced by MARK."""
    if not text:
        return text
    for pattern in _WHOLE:
        text = pattern.sub(MARK, text)
    for pattern in _VALUE:
        text = pattern.sub(_replace, text)
    text = _TAIL.sub(MARK, text)
    # Not re.sub: a line that is not a credential must not swallow one written inside its value,
    # as in `env: DB_PASSWORD=…`, so the search resumes right after a skipped name.
    out, pos = [], 0
    while match := _ASSIGN.search(text, pos):
        group = next(name for name in ("double", "single", "value") if match.group(name) is not None)
        if _is_value(match.group("name"), match.group(group), group != "value"):
            out.append(text[pos:match.start()] + _replace(match, group))
            pos = match.end()
        else:
            out.append(text[pos:match.end("name")])
            pos = match.end("name")
    return "".join(out) + text[pos:]


def mask_block(text, in_key=False):
    """Mask one block of a page read in order. A key whose lines sit in separate paragraphs opens in
    one block and closes in a later one: `in_key` carries that across, and every block in between
    becomes MARK. Returns the masked text and whether a key is still open after this block."""
    if in_key:
        end = _KEY_END.search(text)
        if end is None:
            return MARK, True
        text = MARK + text[end.end():]
    opened = [m.end() for m in _KEY_BEGIN.finditer(text)]
    closed = [m.end() for m in _KEY_END.finditer(text)]
    return mask(text), bool(opened) and (not closed or closed[-1] < opened[-1])
