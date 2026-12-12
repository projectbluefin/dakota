"""How strong a disk passphrase is, by the image's password policy.

libpwquality judges it, with the image's /etc/security/pwquality.conf and
its drop-ins: the rules the account page of GNOME Initial Setup uses for
the account password. The installer page and the daemon both ask here, so
the page cannot pass a passphrase the daemon refuses.
"""
from __future__ import annotations

import pwquality

# The levels of the strength bar, as GNOME Initial Setup counts them
# (pages/password/pw-utils.c): 0 nothing typed, 1 refused by the policy,
# 2 weak, 3 and 4 strong, 5 excellent.
REFUSED = 1
TOP = 5

_settings = None


def _policy():
    global _settings
    if _settings is None:
        settings = pwquality.PWQSettings()
        settings.read_config()
        _settings = settings
    return _settings


def level(passphrase: str) -> tuple[int, str]:
    """The strength level of `passphrase`, and why the policy refuses it.

    The reason is libpwquality's own message, translated, or '' when the
    passphrase is allowed.
    """
    if not passphrase:
        return 0, ''
    try:
        score = _policy().check(passphrase)
    except pwquality.PWQError as error:
        return REFUSED, str(error.args[1])
    if score < 50:
        return 2, ''
    if score < 75:
        return 3, ''
    if score < 90:
        return 4, ''
    return TOP, ''


def refusal(passphrase: str) -> str:
    """Why the policy refuses `passphrase`, or '' when it is allowed."""
    found, reason = level(passphrase)
    if found > REFUSED:
        return ''
    return reason or 'The passphrase is empty.'
