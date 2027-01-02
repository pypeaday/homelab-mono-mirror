#!/usr/bin/env python3
"""Inspect and update ghost compose .env files without printing values.

Commands:
  keys SERVICE                         list environment key names only
  set SERVICE KEY=VALUE [...]          set values from the command line
  set SERVICE --stdin                  set values read as KEY=VALUE lines from stdin
  copy SOURCE TARGET KEY [...]         copy selected values without printing them
  unset SERVICE KEY [...]              remove selected keys

SERVICE resolves to compose/ghost/SERVICE on ghost. Use --dir for another
repo-relative or absolute directory, such as infrastructure/notifiq.net.
Use --stdin or copy for secrets. KEY=VALUE command-line arguments are visible
in shell history and process listings.
"""
import argparse
import json
import re
import subprocess
import sys

REPO_ROOT = "/home/nic/homelab-mono"
KEY_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")

REMOTE_CODE = r'''
import json
import os
import re
import sys

KEY_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")

def fail(msg):
    print("compose-env: " + msg, file=sys.stderr)
    sys.exit(1)

def env_key(line):
    if not line or line.lstrip().startswith("#") or "=" not in line:
        return None
    key = line.split("=", 1)[0].strip()
    return key if KEY_RE.fullmatch(key) else None

def env_map(text):
    out = {}
    for line in text.splitlines():
        key = env_key(line)
        if key:
            out[key] = line.split("=", 1)[1]
    return out

def apply_updates(text, updates=None, removals=()):
    updates = updates or {}
    removals = set(removals)
    out = []
    written = set()
    for line in text.splitlines():
        key = env_key(line)
        if key in removals:
            continue
        if key in updates:
            if key not in written:
                out.append(f"{key}={updates[key]}")
                written.add(key)
        else:
            out.append(line)
    for key, value in updates.items():
        if key not in written:
            out.append(f"{key}={value}")
    return "\n".join(out).rstrip("\n") + "\n"

def read_env(path):
    try:
        with open(path, encoding="utf-8") as f:
            return f.read()
    except FileNotFoundError:
        return ""

def write_env(path, text, store_path=None):
    write_path = os.path.realpath(path) if os.path.islink(path) else path
    if store_path:
        store_dir = os.path.dirname(store_path)
        os.makedirs(store_dir, mode=0o700, exist_ok=True)
        os.chmod(store_dir, 0o700)
        write_path = store_path
    directory = os.path.dirname(write_path)
    if not os.path.isdir(directory):
        fail(f"directory does not exist: {directory}")
    tmp = write_path + ".tmp-compose-env"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
    os.chmod(tmp, 0o600)
    os.replace(tmp, write_path)
    if store_path and os.path.abspath(path) != os.path.abspath(write_path):
        if not (os.path.islink(path) and os.path.realpath(path) == os.path.realpath(write_path)):
            tmp_link = path + ".tmp-compose-env-link"
            try:
                os.unlink(tmp_link)
            except FileNotFoundError:
                pass
            os.symlink(write_path, tmp_link)
            os.replace(tmp_link, path)

def main():
    req = PAYLOAD
    op = req["op"]
    path = req.get("path", "")
    if op == "keys":
        print(json.dumps({"keys": sorted(env_map(read_env(path)))}))
        return
    if op == "set":
        text = apply_updates(read_env(path), updates=req["updates"])
        write_env(path, text, req.get("store_path"))
        print(json.dumps({"updated": sorted(req["updates"])}))
        return
    if op == "unset":
        before = env_map(read_env(path))
        text = apply_updates(read_env(path), removals=req["keys"])
        write_env(path, text, req.get("store_path"))
        present = sorted(k for k in req["keys"] if k in before)
        absent = sorted(k for k in req["keys"] if k not in before)
        print(json.dumps({"removed": present, "absent": absent}))
        return
    if op == "copy":
        src = env_map(read_env(req["source_path"]))
        missing = sorted(k for k in req["keys"] if k not in src)
        if missing:
            fail("source lacks keys: " + ", ".join(missing))
        updates = {k: src[k] for k in req["keys"]}
        text = apply_updates(read_env(req["target_path"]), updates=updates)
        write_env(req["target_path"], text, req.get("store_path"))
        print(json.dumps({"copied": sorted(req["keys"])}))
        return
    fail(f"unknown op {op!r}")

main()
'''


def fail(msg):
    sys.exit(f"compose-env: {msg}")


SERVICE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")


def service_path(service, directory=None):
    if not SERVICE_RE.fullmatch(service):
        fail(f"invalid service name {service!r}")
    if directory:
        if directory.startswith("/"):
            return directory.rstrip("/") + "/.env"
        return f"{REPO_ROOT}/{directory.strip('/')}/.env"
    return f"{REPO_ROOT}/compose/ghost/{service}/.env"


def store_path(service):
    if not SERVICE_RE.fullmatch(service):
        fail(f"invalid service name {service!r}")
    return f"/tank/encrypted/docker/compose-env-zfs/{service}/.env"


def remote(payload):
    encoded = json.dumps(payload)
    program = "import json\nPAYLOAD = json.loads(" + json.dumps(encoded) + ")\n" + REMOTE_CODE
    result = subprocess.run(
        ["ssh", "ghost", "python3", "-"],
        input=program,
        capture_output=True,
        text=True,
        timeout=30,
    )
    if result.returncode != 0:
        fail(result.stderr.strip() or "remote operation failed")
    try:
        return json.loads(result.stdout)
    except json.JSONDecodeError:
        fail(f"unexpected remote response: {result.stdout[:200]}")


def parse_assignment(text):
    if "=" not in text:
        fail(f"expected KEY=VALUE, got {text!r}")
    key, value = text.split("=", 1)
    key = key.strip()
    if not KEY_RE.fullmatch(key):
        fail(f"invalid environment key {key!r}")
    if "\n" in value or "\r" in value:
        fail(f"value for {key} contains a newline")
    return key, value


def read_stdin_updates():
    updates = {}
    for raw in sys.stdin.read().splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        key, value = parse_assignment(line)
        updates[key] = value
    if not updates:
        fail("stdin contained no KEY=VALUE lines")
    return updates


def add_common_dir(parser):
    parser.add_argument("--dir", help="repo-relative or absolute compose directory on ghost")


def command_keys(args):
    out = remote({"op": "keys", "path": service_path(args.service, args.dir)})
    for key in out["keys"]:
        print(key)


def command_set(args):
    updates = read_stdin_updates() if args.stdin else {}
    for item in args.assignments:
        key, value = parse_assignment(item)
        updates[key] = value
    if not updates:
        fail("set needs KEY=VALUE arguments or --stdin")
    out = remote({"op": "set", "path": service_path(args.service, args.dir), "store_path": store_path(args.service), "updates": updates})
    print("updated keys: " + ", ".join(out["updated"]))


def command_copy(args):
    out = remote({
        "op": "copy",
        "source_path": service_path(args.source, args.source_dir),
        "target_path": service_path(args.target, args.target_dir),
        "store_path": store_path(args.target),
        "keys": args.keys,
    })
    print(f"copied keys from {args.source} to {args.target}: " + ", ".join(out["copied"]))


def command_unset(args):
    out = remote({"op": "unset", "path": service_path(args.service, args.dir), "store_path": store_path(args.service), "keys": args.keys})
    if out["removed"]:
        print("removed keys: " + ", ".join(out["removed"]))
    if out["absent"]:
        print("already absent: " + ", ".join(out["absent"]))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("keys", help="list key names without values")
    p.add_argument("service")
    add_common_dir(p)
    p.set_defaults(fn=command_keys)

    p = sub.add_parser("set", help="set environment keys")
    p.add_argument("service")
    p.add_argument("assignments", nargs="*", metavar="KEY=VALUE")
    p.add_argument("--stdin", action="store_true", help="read KEY=VALUE lines from stdin")
    add_common_dir(p)
    p.set_defaults(fn=command_set)

    p = sub.add_parser("copy", help="copy keys between services without printing values")
    p.add_argument("source")
    p.add_argument("target")
    p.add_argument("keys", nargs="+")
    p.add_argument("--source-dir", help="repo-relative or absolute source compose directory on ghost")
    p.add_argument("--target-dir", help="repo-relative or absolute target compose directory on ghost")
    p.set_defaults(fn=command_copy)

    p = sub.add_parser("unset", help="remove environment keys")
    p.add_argument("service")
    p.add_argument("keys", nargs="+")
    add_common_dir(p)
    p.set_defaults(fn=command_unset)

    args = ap.parse_args()
    args.fn(args)


if __name__ == "__main__":
    main()
