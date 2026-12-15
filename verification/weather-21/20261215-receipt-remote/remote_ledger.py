"""Transport model for edition receipts using a trusted disposable Git remote."""
from dataclasses import dataclass
from hashlib import sha256
import re
from uuid import uuid4

from receipt_ledger import GENESIS, Ledger
from edition_visibility import SHA

RECEIPT_PATH = re.compile(r"editions/\d{4}-\d\d-\d\d/([0-9a-f]{64})\.json")


class RemoteLedgerError(RuntimeError):
    pass


@dataclass(frozen=True)
class Publication:
    tip: str
    candidate: str
    attempts: int
    push_ack: bool


class RemoteLedger:
    def __init__(self, worktree, remote_url, *, ledger_ref, anchor):
        self.worktree = worktree
        self.repo = Ledger(worktree)
        self.remote_url = remote_url
        if not ledger_ref.startswith("refs/heads/"):
            raise ValueError("expected explicit ledger branch ref")
        self.repo.git("check-ref-format", ledger_ref)
        if not SHA.fullmatch(anchor) or anchor == GENESIS:
            raise ValueError("trusted bootstrap commit required")
        self.anchor = anchor
        self.ledger_ref = ledger_ref

    def checked_tip(self, anchor=None, *, max_steps=128):
        anchor = self.anchor if anchor is None else anchor
        if not SHA.fullmatch(anchor) or anchor == GENESIS:
            raise ValueError("trusted checkpoint required")
        scratch = "refs/weather-visibility-fetch/" + uuid4().hex
        self.repo.git("fetch", "--no-tags", "--no-write-fetch-head", "--",
                      self.remote_url, self.ledger_ref + ":" + scratch)
        try:
            tip = self.repo.git("rev-parse", "--verify", scratch+"^{commit}").stdout.decode().strip()
            # Validate linear add-only history, not just existence of an ancestor.
            child = tip
            steps = 0
            while child != anchor:
                if steps >= max_steps:
                    raise RemoteLedgerError("checkpoint too far; no receipt lineage confirmed")
                rec = self.repo.git("rev-list", "--parents", "-n1", child).stdout.decode().split()
                if len(rec) != 2:
                    raise RemoteLedgerError("receipt history did not extend checkpoint linearly")
                parent = rec[1]
                change = self.repo.git("diff-tree", "-r", "--no-commit-id", "--no-renames",
                                       "--name-status","-z",parent,child).stdout
                bits = change.decode().split("\0")
                if len(bits) != 3 or bits[0] != "A" or bits[2]:
                    raise RemoteLedgerError("receipt commit did more than append one record")
                path = bits[1]
                matched = RECEIPT_PATH.fullmatch(path)
                if not matched:
                    raise RemoteLedgerError("unexpected new ledger path")
                content = self.repo.git("show",child+":"+path).stdout
                if len(content) > 4096 or sha256(content).hexdigest()!=matched[1]:
                    raise RemoteLedgerError("receipt bytes do not match its path")
                child = parent
                steps += 1
            return tip
        finally:
            self.repo.git("update-ref", "-d", scratch)

    def publish(self, receipt, *, before_push=None, attempts=4):
        current = self.checked_tip()
        for attempt in range(1, attempts+1):
            candidate_ref = "refs/weather-visibility-writes/" + uuid4().hex
            local = Ledger(self.worktree,ref=candidate_ref)
            self.repo.git("update-ref",candidate_ref,current,GENESIS)
            try:
                child = local.append(receipt)
            finally:
                self.repo.git("update-ref","-d",candidate_ref)
            if child == current:
                return Publication(current, child, attempt, False)
            if before_push is not None:
                before_push(attempt, current)
            res = self.repo.git("push", "--porcelain", "--", self.remote_url,
                               child+":"+self.ledger_ref, check=False)
            seen = self.checked_tip(current)
            # Lost acknowledgement can still be reconciled from the trusted
            # remote, including a successor after this commit.
            if self.repo.git("merge-base","--is-ancestor",child,seen,check=False).returncode==0:
                return Publication(seen, child, attempt, res.returncode==0)
            if res.returncode==0:
                raise RemoteLedgerError("push success was not confirmed by receipt branch")
            if seen == current:
                raise RemoteLedgerError("push failed with no remote branch progress")
            current = seen
        raise RemoteLedgerError("receipt race did not converge in the retry budget")
