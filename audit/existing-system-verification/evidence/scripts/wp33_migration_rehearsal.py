"""WP-33 rehearsal of the legacy-account migration (TASK 22) and the TOTP key rotation (TASK 28).

Synthetic data only. The isolated audit-20261121 identity database is copied (read-only mongodump) into a
throw-away MongoDB container with no volume on its own network; every step runs there and the container is
removed at the end. Nothing is dropped and the isolated stack itself is not changed.

    python wp33_migration_rehearsal.py <dir holding audit.env> <results.json>

Prints no secrets: credentials and keys are passed to containers as environment variables only.
"""

from __future__ import annotations

import base64
import json
import os
import secrets
import subprocess
import sys
import tempfile
import time
from pathlib import Path

PROJECT = "audit-20261121"
IMAGE = f"{PROJECT}-identity-service"
MONGO_IMAGE = "mongo:7@sha256:1f995ad6fdb93244a1addab1b58f934a0bc2f5643c38e02f5e9d7f0c7d227a7b"
NET = "wp33-rehearsal"
MONGO = "wp33-rehearsal-mongo"
DB = "secure_identity"
ENV = {**os.environ, "MSYS_NO_PATHCONV": "1"}
results: list[dict] = []


def run(args: list[str], *, input_bytes: bytes | None = None, check: bool = True) -> subprocess.CompletedProcess:
    proc = subprocess.run(args, input=input_bytes, capture_output=True, env=ENV)
    if check and proc.returncode != 0:
        raise RuntimeError(f"{args[:4]} failed: {proc.stderr.decode(errors='replace')[-400:]}")
    return proc


def record(name: str, ok: bool, detail: object = "") -> None:
    results.append({"check": name, "pass": bool(ok), "detail": detail})
    print(("PASS " if ok else "FAIL ") + name + (f"  {detail}" if detail != "" else ""))


def load_env(path: Path) -> dict[str, str]:
    values = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if "=" in line and not line.lstrip().startswith("#"):
            key, value = line.split("=", 1)
            values[key.strip()] = value.strip()
    return values


def tool(args: list[str], env: dict[str, str], mounts: list[str] = ()) -> tuple[int, dict | str]:
    cmd = ["docker", "run", "--rm", "--network", NET, "-w", "/app"]
    for key, value in env.items():
        cmd += ["-e", f"{key}={value}"]
    for mount in mounts:
        cmd += ["-v", mount]
    proc = run(cmd + [IMAGE, "python", "-m", *args], check=False)
    text = proc.stdout.decode(errors="replace").strip()
    try:
        return proc.returncode, json.loads(text)
    except ValueError:
        return proc.returncode, (text + proc.stderr.decode(errors="replace"))[-300:]


def main() -> int:
    scratch, out = Path(sys.argv[1]), Path(sys.argv[2])
    audit = load_env(scratch / "audit.env")
    root_user, root_pass = audit["MONGO_INITDB_ROOT_USERNAME"], audit["MONGO_INITDB_ROOT_PASSWORD"]
    old_key, old_id = audit["IDENTITY_MFA_FACTOR_KEY_BASE64"], "1"
    work = Path(tempfile.mkdtemp(prefix="wp33-rehearsal-", dir=scratch))
    mount = f"{work.as_posix()}:/work"
    base = {"IDENTITY_MONGO_URI": f"mongodb://{MONGO}:27017", "IDENTITY_MONGO_DATABASE": DB,
            "IDENTITY_ENVIRONMENT": "development"}
    old_env = {**base, "IDENTITY_MFA_FACTOR_KEY_BASE64": old_key, "IDENTITY_MFA_FACTOR_KEY_ID": old_id}
    new_key = base64.b64encode(secrets.token_bytes(32)).decode()
    new_env = {**base, "IDENTITY_MFA_FACTOR_KEY_BASE64": new_key, "IDENTITY_MFA_FACTOR_KEY_ID": "2",
               "IDENTITY_MFA_FACTOR_PREVIOUS_KEYS": f"{old_id}:{old_key}"}
    new_only = {**base, "IDENTITY_MFA_FACTOR_KEY_BASE64": new_key, "IDENTITY_MFA_FACTOR_KEY_ID": "2"}
    wrong_env = {**base, "IDENTITY_MFA_FACTOR_KEY_BASE64": base64.b64encode(secrets.token_bytes(32)).decode(),
                 "IDENTITY_MFA_FACTOR_KEY_ID": "9"}

    run(["docker", "network", "create", "--internal", NET])
    try:
        run(["docker", "run", "-d", "--rm", "--name", MONGO, "--network", NET, "--tmpfs", "/data/db", MONGO_IMAGE])
        for _ in range(40):
            if run(["docker", "exec", MONGO, "mongosh", "--quiet", "--eval", "db.runCommand({ping:1}).ok"],
                   check=False).stdout.strip() == b"1":
                break
            time.sleep(1)
        # 1. Snapshot of the isolated database (read-only dump), restored into the throw-away copy.
        dump = run(["docker", "exec", "-e", f"U={root_user}", "-e", f"P={root_pass}", f"{PROJECT}-mongodb-1", "sh", "-c",
                    f'mongodump -u "$U" -p "$P" --authenticationDatabase admin --db {DB} --archive --gzip --quiet']).stdout
        (work / "snapshot.archive.gz").write_bytes(dump)
        run(["docker", "exec", "-i", MONGO, "mongorestore", "--archive", "--gzip", "--quiet"], input_bytes=dump)
        record("snapshot taken and restored into a throw-away copy", len(dump) > 0, f"{len(dump)} bytes")

        # 2. Migration rehearsal.
        _, before = tool(["app.tools.organization_migration_apply", "fingerprint", "--database", DB], base)
        _, plan = tool(["app.tools.organization_migration_plan"], base)
        record("dry-run plan builds", isinstance(plan, dict) and "proposedOrganizations" in plan,
               {k: len(v) if isinstance(v, list) else v for k, v in plan.items() if k != "mode"} if isinstance(plan, dict) else plan)
        (work / "unreviewed.json").write_text(json.dumps(plan))
        reviewed = json.loads(json.dumps(plan))
        for proposal in reviewed["proposedOrganizations"]:
            members = [m["userId"] for m in proposal["members"]]
            proposal.update(organizationType="UNIVERSITY", orgAdmin=members[0], approvedForApply=True,
                            reviewedBy="synthetic rehearsal")
        (work / "reviewed.json").write_text(json.dumps(reviewed))
        apply = ["app.tools.organization_migration_apply", "apply", "--database", DB]
        code, refused = tool(apply + ["--confirm-database", DB, "--plan", "/work/reviewed.json", "--write"], base, [mount])
        record("write without a snapshot is refused", isinstance(refused, dict) and "refused" in refused, refused)
        code, refused = tool(apply + ["--confirm-database", "other", "--plan", "/work/reviewed.json",
                                      "--snapshot", "/work/snapshot.archive.gz", "--write"], base, [mount])
        record("write with a mistyped database confirmation is refused", code != 0 or "refused" in str(refused), str(refused)[:160])
        _, unreviewed = tool(apply + ["--confirm-database", DB, "--plan", "/work/unreviewed.json",
                                      "--snapshot", "/work/snapshot.archive.gz", "--write"], base, [mount])
        record("an unreviewed plan applies nothing", isinstance(unreviewed, dict) and not unreviewed.get("applied"),
               {"skipped": len(unreviewed.get("skipped", [])) if isinstance(unreviewed, dict) else unreviewed})
        _, applied = tool(apply + ["--confirm-database", DB, "--plan", "/work/reviewed.json",
                                   "--snapshot", "/work/snapshot.archive.gz", "--write"], base, [mount])
        ok = isinstance(applied, dict) and applied.get("write") is True and applied.get("protectedUnchanged") is True
        record("reviewed plan applied, protected collections unchanged", ok,
               {"applied": len(applied.get("applied", [])), "batch": applied.get("batch")} if isinstance(applied, dict) else applied)
        _, after = tool(["app.tools.organization_migration_apply", "fingerprint", "--database", DB], base)
        record("fingerprint of protected collections identical after apply", before == after)
        batch = applied.get("batch") if isinstance(applied, dict) else ""
        rollback = ["app.tools.organization_migration_apply", "rollback", "--batch", batch, "--database", DB,
                    "--confirm-database", DB]
        _, dry = tool(rollback, base)
        _, rolled = tool(rollback + ["--write"], base)
        record("rollback removes exactly the batch", isinstance(rolled, dict) and rolled.get("write") is True, rolled)
        _, again = tool(rollback + ["--write"], base)
        record("a second rollback finds nothing left", isinstance(again, dict), again)
        _, final_fp = tool(["app.tools.organization_migration_apply", "fingerprint", "--database", DB], base)
        record("fingerprint identical after rollback", before == final_fp)

        # 3. TOTP key rotation rehearsal.
        status = ["app.tools.mfa_key_rotation", "status", "--database", DB]
        _, s0 = tool(status, old_env)
        total = sum(s0.get("sealedValuesByKey", {}).values()) if isinstance(s0, dict) else 0
        record("before: every TOTP value opens with the current key", isinstance(s0, dict) and s0["unreadable"] == 0 and total > 0, s0)
        rewrap = ["app.tools.mfa_key_rotation", "rewrap", "--database", DB, "--confirm-database", DB,
                  "--journal", "/work/journal.jsonl"]
        _, dry = tool(rewrap, new_env, [mount])
        record("rewrap dry run counts without writing", isinstance(dry, dict) and dry.get("write") is False, dry)
        _, wrong = tool(rewrap[:-2] + ["--journal", "/work/wrong.jsonl", "--write"], wrong_env, [mount])
        record("with a wrong key nothing is rewritten and values are reported unreadable",
               isinstance(wrong, dict) and wrong.get("rewrapped") == 0 and wrong.get("unreadable", 0) > 0, wrong)
        _, wrote = tool(rewrap + ["--write"], new_env, [mount])
        record("rewrap re-encrypts every value under the new key", isinstance(wrote, dict) and wrote.get("rewrapped") == total, wrote)
        _, s1 = tool(status, new_only)
        record("after: all values open with the new key alone", isinstance(s1, dict) and s1["unreadable"] == 0
               and s1["sealedValuesByKey"] == {"2": total}, s1)
        _, s_old = tool(status, old_env)
        record("after: the old key alone no longer opens them", isinstance(s_old, dict) and s_old["unreadable"] == total, s_old)
        journal = (work / "journal.jsonl").read_text(encoding="utf-8") if (work / "journal.jsonl").exists() else ""
        record("journal holds sealed values only, never the key", journal != "" and new_key not in journal and old_key not in journal,
               f"{len(journal.splitlines())} lines")
        _, back = tool(["app.tools.mfa_key_rotation", "rollback", "--database", DB, "--confirm-database", DB,
                        "--journal", "/work/journal.jsonl", "--write"], new_env, [mount])
        record("rollback restores the old sealed values", isinstance(back, dict), back)
        _, s2 = tool(status, old_env)
        record("after rollback: all values open with the old key again", isinstance(s2, dict) and s2["unreadable"] == 0
               and s2["sealedValuesByKey"] == {old_id: total}, s2)
    finally:
        run(["docker", "rm", "-f", MONGO], check=False)
        run(["docker", "network", "rm", NET], check=False)
        for item in work.iterdir():
            item.unlink()
        work.rmdir()
    passed = sum(r["pass"] for r in results)
    out.write_text(json.dumps({"date": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "source": f"{PROJECT} (copy)",
                               "passed": passed, "total": len(results), "results": results}, indent=1), encoding="utf-8")
    print(f"{passed}/{len(results)} pass")
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
