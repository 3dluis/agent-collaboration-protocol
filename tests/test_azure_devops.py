import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from acp.git.azure_devops import AzureDevOps
from acp.integration.merge_queue import MergeQueue
from acp.sessions.bootstrap import start
from acp.storage import ACPError, Storage


class _Response(io.BytesIO):
    def __enter__(self): return self
    def __exit__(self, *args): self.close()


class AzureAdapterTest(unittest.TestCase):
    def test_ref_filter_exact_and_pr_contract(self):
        seen = []
        def transport(request, timeout):
            seen.append((request.get_method(), request.full_url, request.data))
            if "/refs?" in request.full_url:
                doc = {"value": [{"name": "refs/heads/develop-old", "objectId": "b" * 40},
                                 {"name": "refs/heads/develop", "objectId": "a" * 40}]}
            elif request.get_method() == "POST":
                doc = {"pullRequestId": 7, "status": "active",
                       "sourceRefName": "refs/heads/feature/OT-1/abc",
                       "targetRefName": "refs/heads/develop"}
            else:
                doc = {"value": []}
            return _Response(json.dumps(doc).encode())
        client = AzureDevOps("org", "project", "repo", token="fake", transport=transport)
        self.assertEqual("a" * 40, client.ref_oid("develop"))
        self.assertIsNone(client.find_active_pr("feature/OT-1/abc", "develop", "marker"))
        self.assertEqual(7, client.create_pr("feature/OT-1/abc", "develop", "title", "marker")["pullRequestId"])
        body = json.loads(seen[-1][2])
        self.assertEqual("refs/heads/feature/OT-1/abc", body["sourceRefName"])
        self.assertEqual("refs/heads/develop", body["targetRefName"])
        self.assertTrue(all("api-version=7.1" in item[1] for item in seen))
        with self.assertRaises(ACPError): AzureDevOps("org/evil", "p", "r", token="fake")

    def test_queue_submits_once_and_rejects_remote_drift(self):
        with tempfile.TemporaryDirectory() as temporary:
            prior = os.environ.get("ACP_HOME")
            os.environ["ACP_HOME"] = str(Path(temporary) / "state")
            try:
                s = Storage(); s.init()
                session = start(s, "CODEX", project="P")
                sid = session["session_id"]
                agent = s.read(f"sessions/{sid}.json")["agent_id"]
                oid_source, oid_target = "a" * 40, "b" * 40
                entry = {"queue_id": "queue1", "changeset_id": "changeset1", "session_id": sid,
                         "source_branch": "feature/OT-1/abc", "target_branch": "develop",
                         "source_oid": oid_source, "target_oid": oid_target,
                         "state": "QUEUED", "priority": 5, "created_at": "2026-01-01", "revision": 0}
                s.publish("merge-queues/queue1.json", entry)
                class Client:
                    def __init__(self): self.target = oid_target; self.created = 0
                    def ref_oid(self, branch):
                        return oid_source if branch.startswith("feature/") else self.target
                    def find_active_pr(self, *args): return None
                    def create_pr(self, *args):
                        self.created += 1
                        return {"pullRequestId": 10, "status": "active"}
                client = Client()
                queue = MergeQueue(s)
                with patch("acp.integration.merge_queue.quality_gate", return_value={"passed": True}):
                    client.target = "c" * 40
                    with self.assertRaises(ACPError): queue.submit_pr("queue1", agent, client)
                    self.assertEqual(0, client.created)
                    client.target = oid_target
                    self.assertEqual("PR_OPEN", queue.submit_pr("queue1", agent, client)["state"])
                    self.assertEqual(10, queue.submit_pr("queue1", agent, client)["provider_pr_id"])
                    self.assertEqual(1, client.created)
            finally:
                if prior is None: os.environ.pop("ACP_HOME", None)
                else: os.environ["ACP_HOME"] = prior
