"""Remembers logins in the computer's own password store, only when asked to.

Windows: Credential Manager. macOS: Keychain. Linux: Secret Service.
Nothing is ever written to a file in this project.
"""
import json
import logging

import keyring

SERVICE = "QueryVerse"
log = logging.getLogger("queryverse")


def available():
    try:
        return keyring.get_keyring().priority >= 1
    except Exception:
        return False


def load(name):
    try:
        text = keyring.get_password(SERVICE, name) if available() else None
        return json.loads(text) if text else None
    except Exception as e:
        log.warning("couldn't read saved login %s: %s", name, type(e).__name__)
        return None


def save(name, value):
    try:
        keyring.set_password(SERVICE, name, json.dumps(value))
        return True
    except Exception as e:
        log.warning("couldn't save login %s: %s", name, type(e).__name__)
        return False


def forget(name):
    try:
        if available() and keyring.get_password(SERVICE, name) is not None:
            keyring.delete_password(SERVICE, name)
    except Exception as e:
        log.warning("couldn't remove saved login %s: %s", name, type(e).__name__)
