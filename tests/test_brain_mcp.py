"""End-to-end stdio SDK clients. Install the adapter's pinned MCP dependency to run."""

import asyncio
import json
import os
import tempfile
from pathlib import Path
import subprocess
import sys
import time
import unittest

try:
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client
except ImportError:
    ClientSession = None


@unittest.skipUnless(ClientSession, "requires the MCP SDK")
class ClientDemo(unittest.TestCase):
    def test_two_clients_and_original_evidence(self):
        scripts = Path(
            os.environ.get(
                "BRAIN_TEST_SCRIPTS", Path(__file__).resolve().parents[1] / "scripts"
            )
        )
        with tempfile.TemporaryDirectory(dir="/tmp") as root:
            env = dict(
                os.environ, SELFLAYER_BRAIN_HOME=root, SELFLAYER_BRAIN_LEXICAL_ONLY="1"
            )
            for name in ("writer", "editor"):
                subprocess.run(
                    [
                        sys.executable,
                        "-B",
                        scripts / "brain.py",
                        "grant",
                        name,
                        "lab",
                        "--write",
                    ],
                    env=env,
                    check=True,
                    capture_output=True,
                )
            process = subprocess.Popen(
                [sys.executable, "-B", scripts / "brain.py", "serve"], env=env
            )
            try:
                for _ in range(120):
                    if (Path(root) / "brain.sock").exists():
                        break
                    time.sleep(0.03)

                async def call(client, name, args):
                    params = StdioServerParameters(
                        command=sys.executable,
                        args=["-B", str(scripts / "brain_mcp.py"), client],
                        env={"SELFLAYER_BRAIN_HOME": root},
                    )
                    async with (
                        stdio_client(params) as (rx, tx),
                        ClientSession(rx, tx) as session,
                    ):
                        await session.initialize()
                        result = await session.call_tool("brain_" + name, args)
                        self.assertFalse(result.is_error, result.content)
                        return result.structured_content or json.loads(
                            result.content[0].text
                        )

                async def demo():
                    first = await call(
                        "writer",
                        "remember",
                        dict(
                            key="one",
                            text="Maya owns a Rose 29.",
                            source="bike inventory",
                        ),
                    )
                    second = await call(
                        "editor",
                        "correct",
                        dict(
                            key="two",
                            target=first["id"],
                            expected_revision=first["revision"],
                            text="Maya sold the Rose 29.",
                            source="sale receipt",
                            effective_from=first["effective_from"],
                        ),
                    )
                    found = await call("writer", "recall", dict(query="Rose"))
                    self.assertEqual(
                        [r["id"] for r in found["results"]], [second["id"]]
                    )
                    old = await call("editor", "get", dict(id=first["id"]))
                    self.assertEqual(old["text"], first["text"])
                    graph = await call(
                        "writer", "neighborhood", dict(id=second["id"], history=True)
                    )
                    self.assertEqual(
                        [(e["source"], e["target"]) for e in graph["edges"]],
                        [(second["id"], first["id"])],
                    )

                asyncio.run(demo())
            finally:
                process.terminate()
                process.wait(5)
