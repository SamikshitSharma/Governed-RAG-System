"""The one-disk student pilot, checked without Azure: shape, limits, approval, bundle, start check and private values."""
import ipaddress
import json
from pathlib import Path
import re
import unittest

ROOT = Path(__file__).resolve().parents[1]
PILOT, PRIVATE = ROOT / "infra" / "student-pilot", ROOT / "infra" / "private-pilot"
# The only identifiers that may be written here: three built-in Azure Policy definitions, the "default access" role and a partition type.
PUBLIC_IDS = {"cccc23c7-8427-4f53-ad12-b6a63eb452b3", "e56962a6-4747-49cd-b67b-bf8b01975c4c", "a08ec900-254a-4555-9bf5-e42af04b5c5c",
              "00000000-0000-0000-0000-000000000000", "0fc63daf-8483-4772-8e79-3d69d8477de4"}


def text(path):
    return (PILOT / path).read_text(encoding="utf-8").replace("\r\n", "\n")


def template(name):
    return json.loads(text(f"azure/{name}.json"))


def resources(name, kind):
    return [r for r in template(name)["resources"] if r["type"] == kind]


class StudentPilotTests(unittest.TestCase):
    def test_the_template_has_one_free_size_machine_one_disk_and_no_public_ipv4_address(self):
        kinds = sorted(r["type"] for r in template("main")["resources"])
        self.assertEqual(kinds, ["Microsoft.Compute/virtualMachines", "Microsoft.DevTestLab/schedules", "Microsoft.Network/networkInterfaces",
                                 "Microsoft.Network/networkSecurityGroups", "Microsoft.Network/networkWatchers",
                                 "Microsoft.Network/publicIPAddresses", "Microsoft.Network/virtualNetworks"])
        machine = resources("main", "Microsoft.Compute/virtualMachines")[0]["properties"]
        self.assertEqual(machine["hardwareProfile"]["vmSize"], "Standard_B2ats_v2")
        self.assertNotIn("dataDisks", machine["storageProfile"])
        disk = machine["storageProfile"]["osDisk"]
        self.assertEqual((disk["diskSizeGB"], disk["deleteOption"]), (64, "Delete"))
        self.assertFalse(machine["diagnosticsProfile"]["bootDiagnostics"]["enabled"])
        self.assertTrue(machine["osProfile"]["linuxConfiguration"]["disablePasswordAuthentication"])
        address = resources("main", "Microsoft.Network/publicIPAddresses")[0]["properties"]
        self.assertEqual(address["publicIPAddressVersion"], "IPv6")
        self.assertEqual(template("main.parameters")["parameters"]["osDiskType"]["value"], "Premium_LRS")

    def test_only_ssh_from_the_operator_comes_in(self):
        rules = [r["properties"] for r in resources("main", "Microsoft.Network/networkSecurityGroups")[0]["properties"]["securityRules"]]
        self.assertEqual([(r["access"], r["destinationPortRange"], r["sourceAddressPrefix"]) for r in rules],
                         [("Allow", "22", "[parameters('operatorIpv6Prefix')]"), ("Deny", "*", "*")])
        self.assertNotIn("defaultValue", template("main")["parameters"]["operatorIpv6Prefix"])
        for secret in ("sshPublicKey", "hostPrivateKey"):
            self.assertEqual(template("main")["parameters"][secret]["type"], "securestring")

    def test_policy_rules_refuse_everything_that_the_pilot_does_not_need(self):
        definition, inner = [next(r for r in template("guardrails")["resources"] if r["type"].endswith(kind)) for kind in ("policyDefinitions", "deployments")]
        rule = definition["properties"]["policyRule"]
        self.assertEqual(rule["then"]["effect"], "deny")
        self.assertIn('"notEquals": "IPv6"', json.dumps(rule))
        self.assertIn("storageProfile.dataDisks[*]", json.dumps(rule))
        rules = {r["name"]: r["parameters"] for r in inner["properties"]["template"]["variables"]["rules"]}
        self.assertEqual(set(rules), {"grag-vm-size", "grag-region", "grag-types", "grag-free-shape"})
        self.assertEqual(rules["grag-vm-size"]["listOfAllowedSKUs"]["value"], ["Standard_B2ats_v2"])
        needed = {r["type"] for r in template("main")["resources"]} | {"Microsoft.Compute/disks"}
        self.assertEqual(set(rules["grag-types"]["listOfResourceTypesAllowed"]["value"]), needed)
        assignment = inner["properties"]["template"]["resources"][0]
        self.assertEqual(assignment["properties"]["enforcementMode"], "Default")
        self.assertEqual(resources("policy-probe", "Microsoft.Network/publicIPAddresses")[0]["properties"]["publicIPAddressVersion"], "IPv4")
        self.assertNotIn("Microsoft.Storage/storageAccounts", needed)

    def test_the_first_boot_file_is_the_one_inside_the_template(self):
        self.assertEqual(template("main")["variables"]["$fxv#0"].replace("\r\n", "\n"), text("guest/cloud-init.yaml"))

    def test_the_network_lock_has_the_same_rules_as_the_bicep_file(self):
        bicep = (PRIVATE / "lock-identity-egress.bicep").read_text(encoding="utf-8")
        expected = {}
        for name, body in re.findall(r"securityRules@[^{]*\{\s*parent: nsg\s*name: '([^']+)'(.*?)\n\}", bicep, re.DOTALL):
            expected["grag-pilot-nsg/" + name] = {k: int(v) if v.isdigit() else v.strip("'")
                                                 for k, v in re.findall(r"^    (\w+): (\d+|'[^']*')$", body, re.MULTILINE)}
        self.assertEqual(len(expected), 3)
        self.assertEqual({r["name"]: r["properties"] for r in template("lock-egress")["resources"]}, expected)

    def test_nothing_is_created_without_a_new_approval_inside_the_limits(self):
        script, example = text("pilot.ps1"), json.loads(text("approval.example.json"))
        self.assertIn("$maxCredit = 2.0; $maxHours = 72;", script)
        self.assertIn(r"$usedDecisions = '^D29(\D|$)'", script)
        self.assertRegex(script, r"\[string\]\$Approval, ")  # No default value: a run without an approval stops.
        for step in ("Rules", "Machine"):
            block = script[script.index(f"  '{step}' {{"):]
            self.assertLess(block.index("Test-Approvals"), block.index("Test-Account"), step)
            self.assertLess(block.index("Test-Account"), block.index("Confirm-Typed"), step)
            self.assertLess(block.index("Confirm-Typed"), re.search(r"deployment (sub|group) create", block).start(), step)
        self.assertEqual((example["creditUsd"], example["maxHours"]), (0, 0))
        self.assertTrue(example["decision"].startswith("EXAMPLE"))
        self.assertLess(set("".join([example["subscriptionSha256"], example["release"]["gitTree"], *example["release"]["images"].values()])), {"0", "1"})
        checked = set(re.findall(r"\$o\.(\w+)", script))
        self.assertLessEqual(checked, set(example))

    def test_the_bundle_holds_exactly_the_files_that_exist_and_that_the_start_script_installs(self):
        make, build, start = text("make-handoff.sh"), text("build-handoff.sh"), text("guest/bootstrap.sh")
        packed = set(" ".join(re.findall(r'^[RG]="([^"]+)"$', make, re.MULTILINE)).split())
        listed = build[build.index("for f in secure_release/"):build.index('do git show "$commit:$f"')]
        listed = re.sub(r"(\S+/)\{([^}]+)\}", lambda m: " ".join(m[1] + name for name in m[2].split(",")), listed.replace("\\\n", " "))
        paths = listed.split()[3:]
        self.assertEqual({Path(p).name for p in paths}, packed)
        self.assertEqual(len(paths), len(packed))
        for path in paths:
            self.assertTrue((ROOT / path).is_file(), path)
        installed = set(re.findall(r"(?<![\w./-])[\w.-]+\.(?:yaml|conf|sh|py|service|timer)(?= )", " ".join(re.findall(r"^install -m 0644 (.+)$", start, re.MULTILINE))))
        self.assertGreater(len(installed), 12)
        self.assertLessEqual(installed, packed)

    def test_both_start_scripts_report_success_only_after_the_release_answered(self):
        for path in (PRIVATE / "bootstrap-guest.sh", PILOT / "guest" / "bootstrap.sh"):
            script = path.read_text(encoding="utf-8")
            commands = "\n".join(line for line in script.splitlines() if not line.lstrip().startswith("#"))
            self.assertNotIn("enable --now", commands, path.name)
            start, check = re.search(r"systemctl start governed-rag-private-pilot(\.service)? \|\| ", script).start(), script.index("check-release.sh \"$limit\" || ")
            failure, success = script.index("BOOTSTRAP_FAILED installed and enabled"), script.index("BOOTSTRAP_COMPLETE installed, started and answering")
            self.assertTrue(start < check < failure < success, path.name)
            self.assertIn("exit 1", script[failure:success], path.name)
            self.assertIn("' EXIT\n", script, path.name)
        recovery = text("guest/governed-rag-recover.sh")
        self.assertEqual(recovery.count("check-release.sh 0"), 2)  # The facts of a failed start are kept before each new attempt.
        for command in ("systemctl start", "docker compose"):
            for position in (m.start() for m in re.finditer(command, recovery)):
                self.assertIn("check-release.sh 0", recovery[:position] + recovery[position:].split("\n", 1)[0])

    def test_the_guest_gives_the_health_checks_as_much_time_as_the_start_command(self):
        limit = int(re.search(r"--wait-timeout (\d+)", text("guest/free-size.conf"))[1])
        whole = int(re.search(r"TimeoutStartSec=(\d+)", text("guest/free-size.conf"))[1])
        values = dict(re.findall(r"^    (\w+): (\d+)s?$", text("guest/compose.override.yaml"), re.MULTILINE))
        allowed = int(values["start_period"]) + int(values["retries"]) * int(values["interval"])
        self.assertLess(limit, whole)
        self.assertGreaterEqual(allowed, 600)

    def test_no_private_value_is_in_the_deployment_files(self):
        for path in sorted(p for p in (ROOT / "infra").rglob("*") if p.is_file() and p.suffix != ".pyc"):
            content, name = path.read_text(encoding="utf-8"), path.relative_to(ROOT).as_posix()
            ids = {i.lower() for i in re.findall(r"\b[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}\b", content)}
            if PILOT in path.parents:
                self.assertLessEqual(ids, PUBLIC_IDS, name)
                self.assertNotRegex(content, r"[A-Za-z]:\\\\?(?!\\\\)[A-Z]", name)  # A path of one computer.
                self.assertNotRegex(content, r"\b[0-9a-f]{64}\b(?<!0{64})", name)
            for mail in re.findall(r"[\w.+-]+@([\w-]+(?:\.[\w-]+)+)", content):
                self.assertTrue(mail.endswith((".invalid", ".example", "example.com")), f"{name}: {mail}")
            for word in re.findall(r"(?<![\w:.])[0-9a-f]{1,4}(?::[0-9a-f]{0,4}){2,7}(?![\w:])", content):
                try:
                    address = ipaddress.ip_address(word)
                except ValueError:
                    continue
                self.assertTrue(not address.is_global or word in {"2606:4700:4700::1111"}, f"{name}: {word}")
            self.assertNotRegex(content, r"-----BEGIN [A-Z ]*PRIVATE KEY-----\n[A-Za-z0-9+/]", name)


if __name__ == "__main__":
    unittest.main()
