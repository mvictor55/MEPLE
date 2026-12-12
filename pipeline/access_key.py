"""Make, list or remove access keys for MEPLE's invite-only "Ask about a bill".

    python -m pipeline.access_key "Rep. Dan Sayre"            make a key (25 questions a day)
    python -m pipeline.access_key "Jennifer Chace" --daily 40   make a key with a different daily limit
    python -m pipeline.access_key --list                        who has a key
    python -m pipeline.access_key --remove "Jennifer Chace"     take a key away

Each run prints two things:
  1. For the person: a sign-in link with their key in it. Send it to them privately; it is shown only once.
  2. For Netlify: the new value of MEPLE_ACCESS_KEYS. Paste it in Netlify (Site configuration >
     Environment variables), then redeploy so the change takes effect.

Netlify stores only a fingerprint (SHA-256) of each key, never the key itself. The list of names and
fingerprints is kept on this PC in access_keys.local.json, which git ignores, so the public repo never names
who has access.
"""
import argparse, hashlib, json, secrets, sys
from pathlib import Path

SITE = "https://me-ple.netlify.app"
LOCAL = Path(__file__).resolve().parent.parent / "access_keys.local.json"


def load() -> dict:
    return json.loads(LOCAL.read_text(encoding="utf-8")) if LOCAL.exists() else {}


def save(keys: dict) -> None:
    LOCAL.write_text(json.dumps(keys, indent=2), encoding="utf-8")


def netlify_value(keys: dict) -> str:
    return json.dumps({h: {"name": v["name"], "daily": v["daily"]} for h, v in keys.items()}, separators=(",", ":"))


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("name", nargs="?", help="who the key is for, as it should appear to them")
    ap.add_argument("--daily", type=int, default=25, help="questions a day (default 25)")
    ap.add_argument("--list", action="store_true", help="list who has a key")
    ap.add_argument("--remove", metavar="NAME", help="take away this person's key")
    a = ap.parse_args(argv)
    keys = load()

    if a.list:
        if not keys:
            print("No keys yet.")
        for v in keys.values():
            print(f"{v['name']}: {v['daily']} a day (made {v.get('made', '?')})")
        return
    if a.remove:
        gone = [h for h, v in keys.items() if v["name"].lower() == a.remove.lower()]
        if not gone:
            sys.exit(f"No key for {a.remove!r}. Run with --list to see names.")
        for h in gone:
            del keys[h]
        save(keys)
        print(f"Removed {a.remove}.")
    elif a.name:
        from datetime import date
        key = secrets.token_urlsafe(24)
        keys[hashlib.sha256(key.encode()).hexdigest()] = {"name": a.name, "daily": a.daily, "made": date.today().isoformat()}
        save(keys)
        print(f"\n1. Send this link to {a.name}, privately. It signs them in on this browser:\n\n   {SITE}/#/access?k={key}\n")
        print("   This key is not saved anywhere you can look it up again. If it's lost, make a new one and remove the old.")
    else:
        ap.print_help()
        return

    print("\n2. In Netlify, set MEPLE_ACCESS_KEYS to this (all on one line), then redeploy:\n")
    print("   " + netlify_value(keys) + "\n")


if __name__ == "__main__":
    main()
