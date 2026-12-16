"""Site text an Admin can change from the frontend's admin page, read from dataconfigs/site_content.json.

  file    the JSON file in DATA_FOLDER (instance/data/) that keeps the changed text, as {key: text}.
  fields  the keys an Admin may change, each with the most characters its text may have. A key is the
          place on the page (the home page marks it with data-qikr-content="<key>"); the page keeps its own
          words and shows the saved text instead only for the keys that have one.

Only the changed text is stored: a key with no saved text shows the page's own words, and saving an empty
text for a key removes it. The text is plain text: the page puts it in with textContent, never as HTML.
Reading and writing follow hacks/jokes.py: one JSON file, a shared lock to read and an exclusive one to write (here on a
lock file beside it, so a save can replace the store whole).
The data file is read once, at startup, and bad data stops the app there with a message naming the key.
load(path) reads another copy instead.
"""
import fcntl
import json
import os
import re

from flask import current_app

PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "dataconfigs", "site_content.json")
KEY = re.compile(r"[a-z_]+(\.[a-z0-9_]+)*")
MAX_CHARS_CAP = 5000  # so a typo in the data file cannot open the route to huge bodies
CONTROL = re.compile(r"[\x00-\x09\x0b-\x1f\x7f]")  # every control character but the newline


class SiteContentError(ValueError):
    """A change an Admin sent that can't be kept. The message names the key, for the 400 answer."""


def _fail(key, problem):
    raise ValueError(f"site_content.json: {key} {problem}")


def _check(data):
    if not isinstance(data, dict):
        _fail("the file", "must be a JSON object")
    name = data.get("file")
    if not isinstance(name, str) or not re.fullmatch(r"[a-z_]+\.json", name):
        _fail("file", "must be a file name such as site_content.json")
    fields = data.get("fields")
    if not isinstance(fields, dict) or not fields:
        _fail("fields", "must be an object of key: most characters")
    for key, most in fields.items():
        if not KEY.fullmatch(key):
            _fail(f"fields.{key}", "must be lowercase words joined by dots, such as hero.lead")
        if not isinstance(most, int) or isinstance(most, bool) or not 1 <= most <= MAX_CHARS_CAP:
            _fail(f"fields.{key}", f"must be a whole number from 1 to {MAX_CHARS_CAP}")
    return data


def load(path=PATH):
    with open(path, encoding="utf-8") as fh:
        return _check(json.load(fh))


RULES = load()


def fields():
    """{key: most characters} for every key an Admin may change."""
    return dict(RULES["fields"])


def _store():
    return os.path.join(current_app.config["DATA_FOLDER"], RULES["file"])


def _lock(exclusive):
    """A lock on a file beside the store, so the store itself can be replaced whole while it is held."""
    handle = open(_store() + ".lock", "a")
    fcntl.flock(handle, fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH)
    return handle


def _load(path):
    """The stored {key: text}, or None when the file is not a JSON object (a save then refuses to write over it)."""
    if not os.path.exists(path):
        return {}
    with open(path, encoding="utf-8") as fh:
        try:
            data = json.load(fh)
        except ValueError:
            return None
    return data if isinstance(data, dict) else None


def read():
    """The saved text, {key: text}. Keys the data file no longer lists are left out."""
    with _lock(exclusive=False) as handle:
        try:
            data = _load(_store()) or {}
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)
    allowed = RULES["fields"]
    return {key: text for key, text in data.items() if key in allowed and isinstance(text, str)}


def clean(changes):
    """Check an Admin's {key: text} and return it trimmed. An empty text means: show the page's own words."""
    if not isinstance(changes, dict) or not changes:
        raise SiteContentError('Send {"content": {"key": "text"}} with at least one key')
    allowed = RULES["fields"]
    cleaned = {}
    for key, text in changes.items():
        if key not in allowed:
            raise SiteContentError(f"{key!r} is not text the admin page can change")
        if not isinstance(text, str):
            raise SiteContentError(f"{key} must be text")
        text = text.strip()
        if CONTROL.search(text):
            raise SiteContentError(f"{key} has a control character")
        if len(text) > allowed[key]:
            raise SiteContentError(f"{key} can have at most {allowed[key]} characters")
        cleaned[key] = text
    return cleaned


def save(changes):
    """Keep checked changes and return all the saved text. An empty text removes that key's saved text.

    The whole read-change-write happens under one exclusive lock. The new text is written to a file beside the store
    and moved over it in one step (os.replace), so a crash mid-write leaves the old text, never half a file. A store
    that is not a JSON object is not written over: that would lose every earlier change."""
    path = _store()
    with _lock(exclusive=True) as handle:
        try:
            data = _load(path)
            if data is None:
                raise SiteContentError(
                    f"The saved site text in {RULES['file']} can't be read; fix or remove that file first")
            for key, text in changes.items():
                if text:
                    data[key] = text
                else:
                    data.pop(key, None)
            temp = f"{path}.{os.getpid()}.tmp"
            with open(temp, "w", encoding="utf-8") as fh:
                json.dump(data, fh, ensure_ascii=False, indent=1, sort_keys=True)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(temp, path)
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)
    return read()
