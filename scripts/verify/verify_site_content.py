#!/usr/bin/env python3
"""Verify site text (api/site_content_api.py, model/site_content.py): anyone reads it, only an Admin changes it,
and every change is checked against model/dataconfigs/site_content.json.

Runs the real app against a throwaway SQLite database and a throwaway DATA_FOLDER, and checksums the real dev DB
before and after to prove it was never touched.

Usage:  python scripts/verify/verify_site_content.py        (from the flask repo root)
Exit:   0 all checks passed, 1 otherwise.
"""
import hashlib, json, os, secrets, sys, tempfile

REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
os.chdir(REPO)
sys.path.insert(0, REPO)
os.environ.setdefault("SECRET_KEY", "verify-site-content")

REAL_DB = os.path.join(REPO, "instance", "volumes", "user_management.db")
PASSWORD = "Aa1!" + secrets.token_urlsafe(16)  # new every run; the accounts live only in a throwaway database
_failures = []


def check(label, cond, detail=""):
    print(("PASS  " if cond else "FAIL  ") + label + (f"   [{detail}]" if detail and not cond else ""))
    if not cond:
        _failures.append(label)


def sha256(path):
    with open(path, "rb") as fh:
        return hashlib.sha256(fh.read()).hexdigest()


def main():
    real_before = sha256(REAL_DB) if os.path.exists(REAL_DB) else None

    import __init__ as pkg
    from sqlalchemy import create_engine
    app, db = pkg.app, pkg.db
    scratch = tempfile.mkdtemp(prefix="sitecontent-")
    with app.app_context():
        db.engines[None] = create_engine(f"sqlite:///{os.path.join(scratch, 'new.db')}")
    import main  # noqa: F401  registers every model and blueprint
    from model import site_content
    from model.user import User
    app.config["TESTING"] = True
    app.config["DATA_FOLDER"] = scratch
    store = os.path.join(scratch, site_content.RULES["file"])

    with app.app_context():
        db.create_all()
        for uid, role in (("zz_admin", "Admin"), ("zz_admin2", "Admin"), ("zz_teacher", "Teacher"),
                          ("zz_teacher2", "Teacher"), ("zz_student", "User")):
            u = User(name=uid, uid=uid, password=PASSWORD, role=role)
            db.session.add(u)
            db.session.commit()
            u.activate()

    def signed_in(uid):
        c = app.test_client()
        r = c.post("/api/authenticate", json={"uid": uid, "password": PASSWORD})
        assert r.status_code == 200, (uid, r.status_code, r.get_json())
        return c

    fields = site_content.fields()
    key = "hero.lead"

    # Reading: anyone, before anything is saved
    with app.test_client() as c:
        r = c.get("/api/site-content")
        body = r.get_json() or {}
        check("anyone reads the site text (GET 200)", r.status_code == 200, r.status_code)
        check("nothing saved yet: content is empty", body.get("content") == {}, body.get("content"))
        check("the answer lists the keys and their limits from site_content.json", body.get("fields") == fields)

    # Changing: refused for anyone but an Admin
    change = {"content": {key: "A changed lead"}}
    with app.test_client() as c:
        r = c.put("/api/site-content", json=change)
        check("a visitor who is not signed in can't change it (401)", r.status_code == 401, r.status_code)
    for uid, who in (("zz_student", "a student"), ("zz_teacher", "a Teacher")):
        r = signed_in(uid).put("/api/site-content", json=change)
        check(f"{who} can't change it (403)", r.status_code == 403, r.status_code)
    check("a refused change saves nothing", not os.path.exists(store) or json.load(open(store)) == {})

    admin = signed_in("zz_admin")
    r = admin.put("/api/site-content", json={"content": {key: "  A changed lead  ", "hero.kicker": "Kicker"}})
    body = r.get_json() or {}
    check("an Admin changes it (PUT 200)", r.status_code == 200, (r.status_code, body))
    check("the text is trimmed and kept", body.get("content", {}).get(key) == "A changed lead", body.get("content"))
    with app.test_client() as c:
        check("anyone then reads the changed text",
              c.get("/api/site-content").get_json()["content"].get(key) == "A changed lead")
    check("the change is in the data file", json.load(open(store)).get(key) == "A changed lead")

    # Bad changes are refused with a message naming the key, and change nothing
    before = json.load(open(store))
    bad = {
        "an unknown key": {"content": {"not.a.field": "x"}},
        "a number instead of text": {"content": {key: 5}},
        "text over the limit": {"content": {key: "x" * (fields[key] + 1)}},
        "a control character": {"content": {key: "bad\x00text"}},
        "no content object": {"text": "x"},
        "an empty content object": {"content": {}},
        "content that is a list": {"content": ["x"]},
    }
    for what, payload in bad.items():
        r = admin.put("/api/site-content", json=payload)
        check(f"{what} is refused (400)",
              r.status_code == 400 and (r.get_json() or {}).get("message"), (r.status_code, r.get_json()))
    r = admin.put("/api/site-content", data="not json", content_type="text/plain")
    check("a body that is not JSON is refused (400)", r.status_code == 400, r.status_code)
    check("refused changes left the saved text as it was", json.load(open(store)) == before)

    # A newline is kept (a lead can have two lines); an empty text goes back to the page's own words
    r = admin.put("/api/site-content", json={"content": {"privacy.text": "Line one\nLine two"}})
    check("a newline in text is kept",
          r.status_code == 200 and r.get_json()["content"].get("privacy.text") == "Line one\nLine two")
    r = admin.put("/api/site-content", json={"content": {key: ""}})
    check("an empty text removes that key's saved text", r.status_code == 200 and key not in r.get_json()["content"])
    check("other saved text is untouched", r.get_json()["content"].get("hero.kicker") == "Kicker")

    # Text that looks like HTML is kept as text: the page shows it with textContent
    r = admin.put("/api/site-content", json={"content": {"hero.kicker": "<b>bold</b>"}})
    check("text that looks like HTML is stored as written, as text",
          r.get_json()["content"].get("hero.kicker") == "<b>bold</b>")

    # A save replaces the file whole and leaves no temporary file behind
    check("no temporary file is left beside the store",
          not [n for n in os.listdir(scratch) if n.endswith(".tmp")], os.listdir(scratch))
    check("the store is a JSON object after every save", isinstance(json.load(open(store)), dict))

    # A store that can't be read is not written over: that would lose every earlier change
    with open(store, "w") as fh:
        fh.write('{"hero.lead": "kept"')  # cut off mid-write
    r = admin.put("/api/site-content", json={"content": {"hero.kicker": "new"}})
    check("a save over a store that can't be read is refused (409)",
          r.status_code == 409 and (r.get_json() or {}).get("message"), (r.status_code, r.get_json()))
    check("the unreadable store is left as it was", open(store).read() == '{"hero.lead": "kept"')
    with app.test_client() as c:
        r = c.get("/api/site-content")
        check("reading an unreadable store answers no saved text, so the page keeps its own words",
              r.status_code == 200 and r.get_json()["content"] == {})
    os.remove(store)

    # The data file is checked at startup
    def refuses(data, words):
        path = os.path.join(scratch, "bad.json")
        with open(path, "w") as fh:
            json.dump(data, fh)
        try:
            site_content.load(path)
        except ValueError as problem:
            return words in str(problem)
        return False
    good = site_content.load()
    check("site_content.json itself loads", good["fields"] == fields)
    check("a key that is not dotted lowercase words is refused at startup",
          refuses({"file": "x.json", "fields": {"Hero Lead": 10}}, "lowercase words"))
    check("a limit that is not a whole number is refused at startup",
          refuses({"file": "x.json", "fields": {"hero.lead": "10"}}, "whole number"))
    check("a huge limit is refused at startup",
          refuses({"file": "x.json", "fields": {"hero.lead": 10 ** 9}}, "whole number"))
    check("a file name with a path is refused at startup",
          refuses({"file": "../x.json", "fields": {"hero.lead": 10}}, "file name"))

    check("the real dev database was not touched",
          real_before == (sha256(REAL_DB) if os.path.exists(REAL_DB) else None))

    print()
    if _failures:
        print(f"{len(_failures)} check(s) failed")
        return 1
    print("All site content checks passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
