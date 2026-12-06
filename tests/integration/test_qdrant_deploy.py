"""Render the actual manifests with kubectl; never contact a cluster."""
from pathlib import Path
import subprocess
import unittest

import yaml


ROOT = Path(__file__).resolve().parents[2]


class QdrantDeploymentTests(unittest.TestCase):
    def test_agent_and_schedules_have_separate_capabilities(self):
        rendered = subprocess.check_output(
            ["kubectl", "kustomize", str(ROOT / "deploy/qdrant")], text=True
        )
        resources = {(obj["kind"], obj["metadata"]["name"]): obj
                     for obj in yaml.safe_load_all(rendered)}
        agent = resources["Deployment", "aims-agent"]["spec"]["template"]["spec"]
        self.assertIn("--qdrant", agent["containers"][0]["args"])
        self.assertFalse(agent["automountServiceAccountToken"])
        read_env = self.secrets(agent)
        self.assertIn("aims-qdrant-reader", read_env)
        self.assertNotIn("aims-notion-reader", read_env)
        # The keyword side collection: read-only for the question server, writable for ingestion only.
        self.assertIn("aims-qdrant-keywords-reader", read_env)
        self.assertNotIn("aims-qdrant-keywords-writer", read_env)
        for mode, schedule in [("incremental", "*/5 * * * *"), ("full", "0 3 * * *")]:
            job = resources["CronJob", f"aims-sync-{mode}"]["spec"]
            self.assertEqual(job["schedule"], schedule)
            self.assertEqual(job["timeZone"], "Asia/Seoul")
            self.assertEqual(job["concurrencyPolicy"], "Forbid")
            pod = job["jobTemplate"]["spec"]["template"]["spec"]
            self.assertIn(mode, pod["containers"][0]["args"])
            self.assertEqual(pod["volumes"][0]["persistentVolumeClaim"]["claimName"], "aims-sync-state")
            self.assertIn("aims-notion-reader", self.secrets(pod))
            self.assertIn("aims-qdrant-writer", self.secrets(pod))
            self.assertNotIn("aims-member-gateway", self.secrets(pod))
            self.assertIn("aims-qdrant-keywords-writer", self.secrets(pod))
            self.assertNotIn("aims-qdrant-keywords-reader", self.secrets(pod))

    @staticmethod
    def secrets(pod):
        return {item["secretRef"]["name"] for item in pod["containers"][0]["envFrom"]
                if "secretRef" in item}
