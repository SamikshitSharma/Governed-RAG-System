"""Stand-in for the Azure CLI. Lets pilot.ps1 run every step on this computer without contacting Azure. Scenario in FAKE_AZ, state in FAKE_STATE."""
import datetime, json, os, sys
a = sys.argv[1:]; s = os.environ["FAKE_AZ"]; f = os.environ["FAKE_STATE"]
when = lambda h: (datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(hours=h)).strftime("%Y-%m-%dT%H:%M:%SZ")
st = json.load(open(f)) if os.path.exists(f) else {"group": s in ("almost", "over", "early", "present"), "rules": False, "machine": False, "disk": False, "until": when({"almost": .5, "over": -1, "long": 80}.get(s, 71.9))}
def out(x): print(json.dumps(x))
def fail(t): sys.stderr.write("ERROR: " + t + "\n"); sys.exit(1)
c = " ".join(a); done = lambda: out({"properties": {"provisioningState": "Succeeded", "parameters": {"zone": {"value": "2"}}}})
until = [x.split("=", 1)[1] for x in a if x.startswith("deleteByUtc=")]
types = ["Microsoft.Compute/disks", "Microsoft.Compute/virtualMachines", "Microsoft.DevTestLab/schedules", "Microsoft.Network/networkInterfaces", "Microsoft.Network/networkSecurityGroups", "Microsoft.Network/networkWatchers",
         "Microsoft.Network/publicIPAddresses", "Microsoft.Network/virtualNetworks"] + (["Microsoft.Storage/storageAccounts"] if s == "extra" else [])
group = "rg-governed-rag-pilot"; items = [{"type": t, "name": "n", "resourceGroup": group} for t in types]
if c.startswith("account show"): out({"id": "1" if s == "othersub" else "0"})
elif c.startswith("rest") and "usageDetails" in c: out({"value": [{"properties": {"resourceGroup": group, "meterName": "P6 LRS Disk", "quantity": .03, "costInUSD": {"charged": .33, "toomuch": 1.6}.get(s, 0)}}]})
elif c.startswith("rest") and "balanceSummary" in c: out({"properties": {"balanceSummary": {"estimatedBalance": {"currency": "USD", "value": 1.2 if s == "nocredit" else 50.0}}}})
elif c.startswith("rest") and "billingProfiles?" in c: out({"value": [{"id": "/p", "properties": {"spendingLimit": "Off" if s == "nolimit2" else "On"}}]})
elif c.startswith("rest") and "billingAccounts?" in c: out({"value": [{"id": "/b"}]})
elif c.startswith("ad app list"): out([{"displayName": "Governed RAG pilot", "appId": "a"}] if st.get("app", True) else [{"displayName": "Governed RAG pilot of someone else", "appId": "b"}])
elif c.startswith("ad app delete"): st.update(app=False, bin=True) if "--id a" in c else fail("wrong app")
elif c.startswith("rest --method delete"): st["bin"] = False
elif c.startswith("rest") and "deletedItems" in c: out({"value": [{"displayName": "Governed RAG pilot", "id": "x"}] if st.get("bin") or s == "bin" else [{"displayName": "other", "id": "y"}]})
elif c.startswith("rest"): out({"subscriptionPolicies": {"quotaId": "AzureForStudents_2018-01-01", "spendingLimit": "Off" if s == "nolimit" else "On"}})
elif c.startswith("vm list"): out([])
elif c.startswith("vm show"): out({"hardwareProfile": {"vmSize": "Standard_B2ats_v2"}, "zones": ["2"], "location": "centralindia"})
elif c.startswith("resource list --resource-type"): out([{"name": "d"}] if st["disk"] else [])
elif c.startswith("resource list --tag"): out([])
elif c.startswith("resource list"): out(items)
elif c.startswith("disk list"): out([{"sku": {"name": "Premium_LRS"}, "diskSizeGB": 128 if s == "shape" else 64, "tier": "P10" if s == "shape" else "P6", "burstingEnabled": None}])
elif c.startswith("network nsg rule list"): out([{"direction": "Outbound", "priority": p, "access": x, "destinationAddressPrefix": d, "destinationPortRange": o} for p, x, d, o in ([] if s == "nolock" else [(100, "Allow", "AzureActiveDirectory", "443")]) + [(120, "Deny", "AzurePlatformIMDS", "*"), (200, "Deny", "*", "*")]])
elif c.startswith("network public-ip list"): out([{"publicIPAddressVersion": "IPv6", "ipAddress": "2001:db8::5"}])
elif c.startswith("group exists"): out(st["group"])
elif c.startswith("group show"): out({"tags": {"workload": "governed-rag-private-pilot", "deleteByUtc": st["until"]}})
elif c.startswith("group delete"): st.update(group=False, machine=False, disk=False)
elif c.startswith("policy definition list"): out([{"name": "governed-rag-free-shape"}] if st["rules"] else [])
elif c.startswith("policy definition delete"): st["rules"] = False
elif c.startswith("deployment sub list"): out([{"name": "governed-rag-rules"}] if st.get("record") else [])
elif c.startswith("deployment sub delete"): st["record"] = False
elif "what-if" in c: print("what-if output")
elif c.startswith("deployment sub create") and until: st.update(group=True, rules=True, record=True, until=until[0]); done()
elif c.startswith("deployment group validate") and "policy-probe-types" in c: done() if s == "notypes" else fail("(RequestDisallowedByPolicy) assignment grag-types")
elif c.startswith("deployment group validate") and "policy-probe" in c: done() if s == "norules" else fail("(RequestDisallowedByPolicy) assignment grag-free-shape")
elif c.startswith("deployment group create"):
    if "azure/main.json" in c and until != [st["until"]]: fail("the machine does not carry the deadline of the group")
    if s == "createfail": st["disk"] = True; json.dump(st, open(f, "w")); fail("AllocationFailed")
    st.update(machine=True, disk=True); done()
else: fail("unexpected call: " + c)
json.dump(st, open(f, "w"))
