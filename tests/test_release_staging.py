"""The staged API context must contain every project module that the staged code imports."""
import ast
from pathlib import Path
import re
import tempfile
import unittest

from secure_release.stage_contexts import API, ROOT, UI, staged_bytes

# Imported inside functions that the release profile never reaches: hosted inference, which release mode does
# not admit, and the raw-folder startup of the retired pre-catalog profile.
DEFERRED = {"enterprise/corpus.py", "ingest.py"}


def project_file(module):
    base = ROOT / module.replace(".", "/")
    for path in (base.with_suffix(".py"), base / "__init__.py"):
        if path.is_file():
            return path.relative_to(ROOT).as_posix()


def imports(path):
    """Yield (imported project file, whether it is imported when the module loads) as release mode sees it."""
    tree = ast.parse((ROOT / path).read_text(encoding="utf-8"))
    local_only = {child for node in ast.walk(tree) if isinstance(node, ast.If) and ast.unparse(node.test) == "not RELEASE_MODE"
                  for statement in node.body for child in ast.walk(statement)}
    inside = {child for node in ast.walk(tree) if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda))
              for child in ast.walk(node)}
    for node in ast.walk(tree):
        if node in local_only:
            continue
        names = []
        if isinstance(node, ast.Import):
            names = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                raise AssertionError(f"{path} uses a relative import; extend this check.")
            names = [node.module] + [f"{node.module}.{alias.name}" for alias in node.names]
        for name in names:
            found = project_file(name)
            if found:
                yield found, node not in inside


class ReleaseStagingTests(unittest.TestCase):
    def test_every_staged_module_exists_once(self):
        self.assertEqual(len(API), len(set(API)))
        self.assertEqual([path for path in API if not (ROOT / path).is_file()], [])

    def test_imports_of_staged_modules_are_staged(self):
        missing = {(path, found) for path in API for found, _ in imports(path) if found not in API}
        at_load = {(path, found) for path in API for found, loads in imports(path) if loads and found not in API}
        self.assertEqual(at_load, set())
        self.assertEqual({found for _, found in missing} - DEFERRED, set())

    def test_no_research_or_catalog_data_is_staged(self):
        self.assertEqual([path for path in API if not path.endswith(".py") or "/data/" in path or "benchmark" in path], [])

    def test_staged_text_has_unix_line_endings_and_binary_files_are_unchanged(self):
        self.assertEqual([path for path in API + UI if b"\r\n" in staged_bytes(ROOT / path)], [])
        with tempfile.TemporaryDirectory() as folder:
            for name, expected in (("a.lock", b"one\ntwo\n"), ("a.woff2", b"one\r\ntwo\r\n")):
                source = Path(folder, name)
                source.write_bytes(b"one\r\ntwo\r\n")
                self.assertEqual(staged_bytes(source), expected)

    def compose(self, name="compose.yaml"):
        """Split a compose file into its service blocks. Comments are left out."""
        text = (ROOT / "secure_release" / name).read_text(encoding="utf-8")
        text = "".join(line for line in text.splitlines(keepends=True) if not line.lstrip().startswith("#"))
        head, _, services = text.partition("\nservices:\n")
        return head, dict(re.findall(r"^  (\w+):\n(.*?)(?=^  \w+:\n|\Z)", services, re.MULTILINE | re.DOTALL))

    def test_compose_fits_under_1gb_budget(self):
        _, services = self.compose()
        self.assertEqual(set(services), {"edge", "api", "ui"})
        limits = [int(re.search(r"^    mem_limit: (\d+)m$", block, re.MULTILINE)[1]) for block in services.values()]
        self.assertLess(sum(limits), 1024)
        self.assertIn("--max-old-space-size=128", (ROOT / "secure_release" / "Dockerfile.ui").read_text(encoding="utf-8"))

    def test_no_container_depends_on_the_network_of_another(self):
        # Docker gives a restarted container a new network namespace and does not retry one that could not join, so a
        # shared namespace leaves the site closed after some failures.
        for name in ("compose.yaml", "compose.entra.yaml"):
            head, services = self.compose(name)
            for block in (head, *services.values()):
                self.assertNotIn("network_mode", block)
        _, services = self.compose()
        self.assertIn("  restart: unless-stopped\n", self.compose()[0])
        for block in services.values():
            self.assertTrue(block.startswith("    <<: *service\n"))
            self.assertNotIn("    restart:", block)

    def test_only_the_edge_can_be_reached_and_only_it_has_a_way_out(self):
        head, services = self.compose()
        networks = head.partition("\nnetworks:\n")[2]
        self.assertEqual(networks, "  front:\n  back:\n    internal: true\n    driver_opts:\n"
                                   "      com.docker.network.bridge.gateway_mode_ipv4: isolated\n")
        self.assertIn("    networks: [front, back]\n", services["edge"])
        self.assertIn('    ports:\n      - "127.0.0.1:${RAG_UI_PORT:-3010}:8080"\n    tmpfs:', services["edge"])
        self.assertIn("    dns: [127.0.0.1]\n", services["edge"])  # Never ask an outside name server where the interface is.
        for name, only_back in (("api", "    networks:\n      back:\n        aliases: [api-inner]\n    environment:\n"), ("ui", "    networks: [back]\n")):
            self.assertIn(only_back, services[name])
            self.assertNotIn("ports:", services[name])
        # The API listens on the address that the inner network gives this name, so the host cannot reach it on another one.
        self.assertIn("      RAG_API_LISTEN: api-inner  #", services["api"])
        server = (ROOT / "secure_release" / "server.py").read_text(encoding="utf-8")
        self.assertIn('uvicorn.run(app, host=os.environ.get("RAG_API_LISTEN", "127.0.0.1"), port=8000,', server)
        head, services = self.compose("compose.entra.yaml")
        self.assertTrue(head.endswith("networks:\n  identity:\n"))
        self.assertIn("    networks: [identity]\n", services["api"])  # The API must reach the identity provider.
        self.assertNotIn("networks:", services["edge"])
        self.assertNotIn("RAG_API_LISTEN", "".join(services.values()))
        self.assertNotIn("aliases", "".join(services.values()))
        self.assertNotIn("ports:", "".join(services.values()))

    def test_the_edge_looks_up_a_restarted_container_again(self):
        # A name without a variable is looked up once, when nginx starts. The address can change at every restart.
        for name in ("nginx.conf", "nginx-entra.conf"):
            cfg = (ROOT / "secure_release" / name).read_text(encoding="utf-8")
            self.assertIn("    resolver 127.0.0.11 valid=2s ipv6=off;\n", cfg)
            targets = re.findall(r"^( +)(?:set \$upstream (\w+);\n +)?proxy_pass (\S+);$", cfg, re.MULTILINE)
            self.assertEqual(len(targets), cfg.count("proxy_pass http"))
            for _, service, target in targets:
                self.assertEqual(target, "http://$upstream:" + {"ui": "3000", "api": "8000"}.get(service, "unknown"))

    def test_the_pilot_service_starts_the_release_again_when_the_docker_engine_does(self):
        # After a crash of the engine Docker treats the containers as stopped on purpose and leaves them off.
        unit = (ROOT / "infra" / "private-pilot" / "governed-rag-private-pilot.service").read_text(encoding="utf-8")
        self.assertIn("\nBindsTo=docker.service\n", unit)
        self.assertIn("\nWantedBy=multi-user.target docker.service\n", unit)
        self.assertLess(unit.index("ExecStartPre=/bin/sh /opt/governed-rag/verify-host.sh"), unit.index("ExecStart=/usr/bin/docker"))

    def test_every_service_has_a_health_check(self):
        # With one check switched off, `up --wait` in Compose 2.40 fails after a good start, and systemd reports a failed service.
        for name, block in self.compose()[1].items():
            self.assertIn("    healthcheck:\n      test:", block, name)
            self.assertNotIn("disable:", block)

    def test_no_health_check_gives_up_before_the_start_command_does(self):
        # Docker calls a container unhealthy after its start period and three failed checks, and `up --wait` then ends at once.
        unit = (ROOT / "infra" / "private-pilot" / "governed-rag-private-pilot.service").read_text(encoding="utf-8")
        wait, whole = (int(re.search(name + r"[ =](\d+)\b", unit)[1]) for name in ("--wait-timeout", "TimeoutStartSec"))
        self.assertLess(wait, whole)
        for name, block in self.compose()[1].items():
            self.assertEqual([int(s) for s in re.findall(r"^      start_period: (\d+)s$", block, re.MULTILINE)], [wait], name)

    def test_the_file_that_next_generates_is_not_a_build_input(self):
        self.assertNotIn("next-env.d.ts", UI)
        self.assertNotIn("next-env.d.ts", (ROOT / "secure_release" / "Dockerfile.ui").read_text(encoding="utf-8"))

    def test_nginx_enforces_fast_upstream_connect_timeout(self):
        for name in ("nginx.conf", "nginx-entra.conf"):
            cfg = (ROOT / "secure_release" / name).read_text(encoding="utf-8")
            self.assertIn("proxy_connect_timeout 3s;", cfg)

    def test_research_summary_reads_release_state_path(self):
        src = (ROOT / "api" / "research.py").read_text(encoding="utf-8")
        self.assertNotIn('Path("/state")', src)
        self.assertIn("read_research(STATE)", src)


if __name__ == "__main__":
    unittest.main()
