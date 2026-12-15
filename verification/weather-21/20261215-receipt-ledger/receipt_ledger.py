"""Local Git model of a trusted observer receipt branch. No remote integration."""
import json
from datetime import timedelta
import os
import subprocess
import tempfile

from edition_visibility import SHA, DIGEST, SCHEMA, HOURS, edition_cutoff, stamp

LEDGER_REF = "refs/heads/edition-observations-fixture"
GENESIS = "0" * 40


class Ledger:
    def __init__(self, path, *, ref=LEDGER_REF):
        self.path = path
        self.ref = ref

    def git(self, *args, content=None, check=True, env=None):
        return subprocess.run(["git", *args], cwd=self.path, input=content,
                              capture_output=True, check=check, env=env)

    def tip(self):
        r = self.git("show-ref", "--verify", "--hash", self.ref, check=False)
        if r.returncode == 0:
            return r.stdout.decode().strip()
        # An explicit ref lookup returning nonzero is not enough to assume absence.
        r = self.git("for-each-ref", "--format=%(refname)", self.ref)
        if self.ref.encode() in r.stdout.splitlines():
            raise RuntimeError("receipt ref exists but could not be read")
        return GENESIS

    def observe_from_data_tip(self, data_tip, candidate, observe_candidate):
        # Caller must obtain data_tip from the authorized publication branch before
        # reading the pinned data. Ancestry alone cannot show that an older
        # commit was ever independently observed as the canonical edition.
        if not all(isinstance(x, str) and SHA.fullmatch(x) for x in (data_tip, candidate)):
            raise ValueError("expected immutable publication and candidate Git commits")
        self.git("cat-file", "-e", f"{data_tip}^{{commit}}")
        if candidate != data_tip:
            raise ValueError("candidate is not the captured publication tip")
        receipt = observe_candidate()
        if receipt["commit"] != candidate:
            raise ValueError("observer returned a different commit")
        return receipt

    def append(self, row, *, attempts=4, before_cas=None):
        day = row["day"]
        cutoff = edition_cutoff(day)
        if (row["schema"] != SCHEMA or not SHA.fullmatch(row["commit"])
                or not DIGEST.fullmatch(row["manifest_sha256"])
                or not cutoff-timedelta(hours=HOURS) <= stamp(row["collected_utc"]) <= stamp(row["prepared_utc"])
                <= stamp(row["observed_utc"]) <= cutoff):
            raise ValueError("invalid receipt")
        selected = {k: row[k] for k in ("schema","day","commit","manifest_sha256",
                                       "collected_utc","prepared_utc","observed_utc")}
        # Normalize times so replayed observations use the same key.
        for k in ("collected_utc", "prepared_utc", "observed_utc"):
            selected[k] = stamp(selected[k]).isoformat()
        # Keep distinct observation instants, including a different producer retry.
        raw = (json.dumps(selected, sort_keys=True, separators=(",",":"))+"\n").encode()
        from hashlib import sha256
        leaf = f"editions/{day}/{sha256(raw).hexdigest()}.json"
        blob = self.git("hash-object","-w","--stdin",content=raw).stdout.decode().strip()
        for i in range(attempts):
            parent = self.tip()
            if parent != GENESIS:
                r = self.git("show",f"{parent}:{leaf}",check=False)
                if r.returncode == 0:
                    if r.stdout != raw:
                        raise ValueError("receipt key exists with different content")
                    return parent
            with tempfile.TemporaryDirectory() as d:
                env = dict(os.environ, GIT_INDEX_FILE=os.path.join(d,"index"))
                if parent != GENESIS:
                    self.git("read-tree",parent,env=env)
                self.git("update-index","--add","--cacheinfo",f"100644,{blob},{leaf}",env=env)
                tree = self.git("write-tree",env=env).stdout.decode().strip()
            parents = [] if parent == GENESIS else ["-p",parent]
            commit = self.git("commit-tree",tree,*parents,"-m","Record observed forecast edition").stdout.decode().strip()
            if before_cas is not None:
                before_cas(i, parent)
            r = self.git("update-ref",self.ref,commit,parent,check=False)
            if r.returncode == 0:
                return commit
            if self.tip() == parent:
                raise RuntimeError("receipt write failed without ref movement")
        raise RuntimeError("receipt ref kept moving; no write confirmed")

    def rows(self, day, pinned_tip):
        edition_cutoff(day)
        if pinned_tip == GENESIS:
            return []
        if not SHA.fullmatch(pinned_tip):
            raise ValueError("receipt reader needs immutable ledger tip")
        from hashlib import sha256
        prefix = f"editions/{day}/"
        paths = self.git("ls-tree","--full-tree","-r","--name-only","-z",pinned_tip,"--",prefix).stdout
        out = []
        for path in paths.decode().split("\0"):
            if not path:
                continue
            name = path.removeprefix(prefix).removesuffix(".json")
            if not DIGEST.fullmatch(name) or path != f"{prefix}{name}.json":
                continue
            raw = self.git("show",f"{pinned_tip}:{path}").stdout
            if len(raw) > 4096 or sha256(raw).hexdigest() != name:
                continue
            try:
                row = json.loads(raw)
                if isinstance(row,dict) and row["day"] == day:
                    out.append(row)
            except (ValueError, KeyError):
                continue
        return out
