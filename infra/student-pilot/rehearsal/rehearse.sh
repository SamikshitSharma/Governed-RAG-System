#!/usr/bin/env bash
# rehearse.sh PYTHON -- every step of pilot.ps1 against fake_az.py. No contact with Azure. Prints pass or FAIL for each expectation.
# It works on a copy of this folder in a small Git repository of its own, because pilot.ps1 accepts only an unchanged checkout. The Azure CLI that it finds
# is the stand-in; in addition its settings folder is empty, so that a real one would have no sign-in to use.
here=$(cd "$(dirname "$0")" && pwd -W); t=$(mktemp -d); mkdir "$t/bin" "$t/azure-config"; tw=$(cd "$t" && pwd -W); export AZURE_CONFIG_DIR="$tw/azure-config"; exec 3>&1; bad_n="$t/bad"; : > "$bad_n"
printf '@"%s" "%s\\fake_az.py" %%*\r\n' "$1" "$here" > "$t/bin/az.cmd"
found=$(PATH="$t/bin:$PATH" powershell.exe -NoProfile -Command '(Get-Command az).Source' | tr -d '\r'); [ "$(cygpath -u "$found")" = "$(cygpath -u "$tw/bin/az.cmd")" ] || { echo "STOP | the stand-in for the Azure CLI is not the first one: $found"; exit 2; }
copy() { mkdir -p "$1/infra" "$1/secure_release"; cp -r "$here/.." "$1/infra/student-pilot"; echo x > "$1/secure_release/x"; git -C "$1" init -q; git -C "$1" config core.autocrlf false; git -C "$1" add infra secure_release; git -C "$1" -c user.name=rehearsal -c user.email=rehearsal@example.invalid -c commit.gpgsign=false commit -qm rehearsal; }
copy "$t/repo"; TREE=$(git -C "$t/repo" rev-parse 'HEAD^{tree}')
approval() { "$1" -I -c 'import datetime,hashlib,json,sys
at=lambda h:(datetime.datetime.now(datetime.timezone.utc)+datetime.timedelta(hours=h)).strftime("%Y-%m-%dT%H:%M:%SZ")
o={"purpose":"governed-rag-student-pilot","decision":"R1","approvedUtc":at(-1),"createBeforeUtc":at(2),"creditUsd":2.0,"maxHours":72,"corpus":"public","testAccounts":3,"riskAcceptedUntilUtc":at(100),"subscriptionSha256":hashlib.sha256(b"0").hexdigest(),"release":{"gitTree":sys.argv[3]}}
def merge(a,b):
    for k,v in b.items(): a[k]=at(v["h"]) if isinstance(v,dict) and list(v)==["h"] else v
merge(o,json.loads(sys.argv[2])); b=json.dumps(o).encode(); open(sys.argv[1],"wb").write(b); print(hashlib.sha256(b).hexdigest())' "$tw/$2.approval" "$3" "$TREE"; }
good=$(approval "$1" good '{}')
allow() { good=$(approval "$PY" "$S" '{}'); A="-Approval $tw/$S.approval -ApprovalSha256 $good"; [ "${1:-}" != rules ] || { "$PY" -I -c 'import datetime,json,sys
u=(datetime.datetime.now(datetime.timezone.utc)+datetime.timedelta(hours=float(sys.argv[3]))).strftime("%Y-%m-%dT%H:%M:%SZ"); open(sys.argv[1],"w",newline="").write(u+"\n"); json.dump({"group":True,"rules":True,"machine":False,"disk":False,"record":True,"until":u},open(sys.argv[2],"w"))' "$tw/$S.approval.used" "$tw/$S.json" "${2:-71.9}"; }; }  # "allow rules": this approval already made the rules
ps() { printf '%b' "$W" | FAKE_AZ=$S FAKE_STATE="$tw/$S.json" PATH="$t/bin:$PATH" powershell.exe -NoProfile -ExecutionPolicy Bypass -File "$tw/${REPO:-repo}/infra/student-pilot/pilot.ps1" "$@" 2>&1 | tr -d '\r' | tr '\n' ' '; }
want() { if grep -q "$3" <<< "$2"; then echo "pass | $1"; else echo "FAIL | $1 | $2" | cut -c1-900; echo x >> "$bad_n"; fi; }
key() { mkdir -p "$t/k-$S"; echo "$tw/k-$S"; }
bad() { S=$1; W='CREATE-RULES\n'; h=$(approval "$PY" "$S" "$3"); o=$(ps -Step Rules -Approval "$tw/$S.approval" -ApprovalSha256 "$h"); want "$2" "$o" "$4"; grep -q '"group": true' "$t/$S.json" 2>/dev/null && { echo "FAIL | $2: something was created"; echo x >> "$bad_n"; }; true; }
PY=$1
( S=good; allow; W='CREATE-RULES\n'; o=$(ps -Step Rules $A); want "good approval: rules created after the typed word, with the deadline" "$o" "USD 1.45, inside the approved USD 2.00.*rules created.*carries the deadline.*delete before: "
  k=$(key); W='CREATE-MACHINE\n'; o=$(ps -Step Machine $A -KeyFolder "$k"); want "machine created with the same deadline, shape and list of resources checked" "$o" "storage account is refused.*only the approved resources exist.*address: 2001:db8::5"
  want "host key recorded for the first connection" "$(cat "$t/k-good/known_hosts")" "^2001:db8::5 ssh-ed25519 AAAA"
  want "the file with the private host key is gone" "$(ls "$t/k-good" | tr '\n' ' ')" "^host-key host-key.pub known_hosts operator-key operator-key.pub $"
  W='LOCK\n'; o=$(ps -Step Lock); want "the way out is closed" "$o" "pass | the way out is closed"
  o=$(ps -Step Costs); want "a zero bill is reported as zero so far" "$o" "highest possible use so far.*ZERO so far"
  W='rg-governed-rag-pilot\n'; o=$(ps -Step Remove); want "group, rule and disk removed" "$o" "rule definition is gone.*deployment record is gone.*no disk is left.*no pilot application is left.*app registration is gone.*REMOVED"
  o=$(ps -Step Remove); want "removing twice is harmless" "$o" "REMOVED"
  W='CREATE-RULES\n'; o=$(ps -Step Rules $A); want "the same approval does not work for a second run" "$o" "STOP | the approval was not used before" ) &
( S=typed; allow; W='yes\n'; o=$(ps -Step Rules $A); want "a wrong typed word stops" "$o" "Stopped by the operator"
  want "and nothing was created" "$(cat "$t/typed.json")" '"group": false' ) &
( bad expired "an expired approval stops" '{"approvedUtc":{"h":-20},"createBeforeUtc":{"h":-1}}' "STOP | the approval has not expired"; bad wide "an approval that is open for more than two days stops" '{"createBeforeUtc":{"h":49}}' "STOP | the approval is not older" ) &
( bad used "the used-up decision D29 stops" '{"decision":"D29"}' "STOP | the decision was not used up"; bad used2 "also as D29-R2" '{"decision":"D29-R2"}' "STOP | the decision was not used up" ) &
( bad purpose "an approval for something else stops" '{"purpose":"other"}' "STOP | the approval names its purpose"; bad risk "an acceptance of the findings that ends too early stops" '{"riskAcceptedUntilUtc":{"h":71}}' "STOP | the acceptance of the known" ) &
( bad amount "an amount above USD 2.00 stops" '{"creditUsd":2.01}' "STOP | the approved credit is above zero"; bad amount0 "a missing amount stops" '{"creditUsd":null}' "STOP | the approved credit is above zero" ) &
( bad small "an amount below the highest possible use stops" '{"creditUsd":1.0}' "STOP | highest possible use"; bad hours "more than 72 hours stops" '{"maxHours":73}' "STOP | the approved time" ) &
( bad othersub "another subscription stops" '{}' "STOP | the subscription is the approved one"; bad tree "another release stops" '{"release":{"gitTree":"0000000000000000000000000000000000000000"}}' "STOP | the approved release" ) &
wait
( bad nolimit2 "a billing profile without spending limit stops" '{}' "STOP | the spending limit of the billing profile"; bad nocredit "too little credit stops" '{}' "STOP | student credit left: USD 1.20" ) &
( bad nolimit "a subscription without spending limit stops" '{}' "STOP | the spending limit is on"; bad corpus "another corpus stops" '{"corpus":"company"}' "STOP | only the public corpus" ) &
( bad accounts "more than three test accounts stop" '{"testAccounts":4}' "STOP | only the public corpus"; S=example; W='CREATE-RULES\n'; x="$t/repo/infra/student-pilot/approval.example.json"; o=$(ps -Step Rules -Approval "$(cygpath -m "$x")" -ApprovalSha256 "$(sha256sum "$x" | cut -c1-64)"); want "the example in the repository is not an approval" "$o" "STOP | the approval names its purpose" ) &
( copy "$t/changed-repo"; TREE=$(git -C "$t/changed-repo" rev-parse 'HEAD^{tree}'); echo >> "$t/changed-repo/infra/student-pilot/azure/main.json"; REPO=changed-repo; bad checkout "a changed template stops" '{}' "STOP | infra and secure_release are unchanged" ) &
( S=present; allow; W='CREATE-RULES\n'; o=$(ps -Step Rules $A); want "a pilot that still exists stops a new one" "$o" "STOP | the pilot group does not exist" ) &
( S=norulesyet; allow; W='CREATE-MACHINE\n'; k=$(key); o=$(ps -Step Machine $A -KeyFolder "$k"); want "no machine without the rules of the same approval" "$o" "STOP | the rules were created with this approval" ) &
( S=ingit; allow rules; W='CREATE-MACHINE\n'; o=$(ps -Step Machine $A -KeyFolder "$tw/repo/infra"); want "a key folder inside Git stops" "$o" "STOP | the key folder is outside Git" ) &
wait
( S=changed; allow; W='CREATE-RULES\n'; o=$(ps -Step Rules -Approval "$tw/$S.approval" -ApprovalSha256 "${good/[0-9]/x}"); want "a changed approval file stops" "$o" "STOP | the approval file is unchanged"; o=$(ps -Step Rules); want "no approval stops" "$o" "STOP | the approval file is unchanged" ) &
( S=norules; allow rules; W='CREATE-MACHINE\n'; k=$(key); o=$(ps -Step Machine $A -KeyFolder "$k"); want "inactive rules stop the machine" "$o" "STOP | the rules are active: a paid IPv4"
  want "and no key or machine was made" "$(ls "$t/k-norules" | wc -l) $(cat "$t/norules.json")" '^0 .*"machine": false' ) &
( S=notypes; allow rules; W='CREATE-MACHINE\n'; k=$(key); o=$(ps -Step Machine $A -KeyFolder "$k"); want "a storage account that is not refused stops the machine" "$o" "STOP | the rules are active: a storage" ) &
( S=createfail; allow rules; W='CREATE-MACHINE\n'; k=$(key); o=$(ps -Step Machine $A -KeyFolder "$k"); want "a failed creation says remove now" "$o" "A disk may exist already"
  want "the private key file is gone after a failure" "$(ls "$t/k-createfail" | tr '\n' ' ')" "^host-key host-key.pub operator-key operator-key.pub $" ) &
wait
( S=shape; allow rules; W='CREATE-MACHINE\n'; k=$(key); o=$(ps -Step Machine $A -KeyFolder "$k"); want "a wrong disk size says remove now" "$o" "not the approved shape" ) &
( S=extra; allow rules; W='CREATE-MACHINE\n'; k=$(key); o=$(ps -Step Machine $A -KeyFolder "$k"); want "an unapproved kind of resource says remove now" "$o" "storageAccounts.*not the approved shape" ) &
( S=long; allow rules 80; W='CREATE-MACHINE\n'; k=$(key); o=$(ps -Step Machine $A -KeyFolder "$k"); want "a deadline more than 72 hours away stops the machine" "$o" "STOP | the group is the pilot and its deadline" ) &
( S=nolock; W='LOCK\n'; o=$(ps -Step Lock); want "a missing rule is noticed" "$o" "STOP | the way out is closed" ) &
( S=charged; W=''; o=$(ps -Step Costs); want "a charge inside the approval is shown" "$o" "CHARGED: USD 0.3300. The limit"; S=toomuch; o=$(ps -Step Costs); want "a charge near the limit says remove now" "$o" "CHARGED: USD 1.6000.*Remove now" ) &
( S=over; W=''; o=$(ps -Step Costs); want "after the deadline the cost step says remove now" "$o" "OVERDUE"; o=$(ps -Step Lock); want "after the deadline no other step runs" "$o" "STOP | the group is the pilot and its deadline is not over"
  o=$(ps -Step Remove -Expired); want "after the deadline removal needs no typed word" "$o" "REMOVED" ) &
wait
( S=bin; W='rg-governed-rag-pilot\n'; o=$(ps -Step Remove); want "an app that stays in the recycle bin is noticed" "$o" "STOP | no pilot application is left" ) &
( S=almost; W=''; o=$(ps -Step Costs); want "half an hour before the deadline the cost step counts 71.5 hours" "$o" "USD 1.44 after 71.5 hours"; o=$(ps -Step Remove -Expired); want "half an hour before the deadline too" "$o" "REMOVED" ) &
( S=early; W=''; o=$(ps -Step Remove -Expired); want "but not two days before it" "$o" "STOP | the deadline is reached"; want "and nothing was removed" "$(cat "$t/early.json")" '"group": true' ) &
wait; n=$(wc -l < "$bad_n"); rm -rf "$t"; echo "REHEARSAL_COMPLETE failed=$n"; exit $((n>0))
