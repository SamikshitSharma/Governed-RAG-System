# One-disk student pilot in Azure

This folder holds everything for a short, private demonstration of the public GOV.UK release on one small machine of an Azure for Students subscription. It is the sanitized form of what ran in December 2026.

**Nothing here is an approval.** `pilot.ps1` refuses to create anything without a new approval file of the owner for exactly one run. The decision D29 of December 2026 is used up and is refused. [approval.example.json](approval.example.json) shows the form and is refused too.

| Mode | Folder | Costs |
| --- | --- | --- |
| One-disk student pilot | `infra/student-pilot` | Uses free monthly amounts of a student subscription. List price if nothing were free: about USD 1.45 for 72 hours |
| Earlier private pilot with two disks | `infra/private-pilot` | Costs money: larger machine, second disk, public IPv4 address |
| First cloud version of the group project | `infra/main.bicep`, `deploy.ps1` | Costs money, needs model provider keys, has no approval check, not maintained |

## What it creates

One `Standard_B2ats_v2` machine (2 CPUs, 1 GiB), one 64 GiB P6 operating system disk with a separate partition for the state, one public IPv6 address, one network card, one network, one security group, one network watcher and one daily stop at 18:30 UTC, all in one resource group. There is no public IPv4 address, no second disk, no storage account and no backup vault. Azure Policy rules in the group refuse them, and `pilot.ps1` creates the machine only after it has seen these rules refuse a paid address and a storage account.

SSH answers only to the /64 network of the operator. The application listens on the loopback address of the machine and is reached through an SSH tunnel. After the installation the way out is closed, except to Microsoft sign-in. Containers cannot reach the metadata addresses of Azure.

## Costs and limits

The free monthly amounts are per subscription, not per machine, and deleting and creating again does not reset them. They end with the free services of the student offer. Other running machines or disks use them up, so `pilot.ps1` stops if there are any. The offer does not promise that every small item, for example data transfer or processor bursts, is free. Treat the list price as the amount that is at risk, read the bill with `-Step Costs`, and read it again three days after the removal, because the bill is late.

`pilot.ps1` never accepts more than USD 2.00 or more than 72 hours. This is a limit of the plan. Azure does not enforce it; the spending limit of the subscription must stay on, and the script checks it.

## Before a run

1. The owner decides on amount, time, release and known security findings, and writes an approval file **outside Git**:

   | Field | Meaning |
   | --- | --- |
   | `decision` | the name of the new decision, never one that was used before |
   | `approvedUtc`, `createBeforeUtc` | at most 48 hours apart |
   | `creditUsd`, `maxHours` | at most 2 and 72, and enough for the list price |
   | `corpus`, `testAccounts` | `public`, and 1 to 3 |
   | `riskAcceptedUntilUtc` | until when the owner accepts the known findings; it must last longer than the run |
   | `subscriptionSha256` | SHA-256 of the subscription ID in small letters, so that the ID itself is in no file |
   | `release` | commit, tree, image tag, the three image IDs and the SHA-256 of the source catalog |

   Note the SHA-256 of the file and pass it separately: `(Get-FileHash $approval).Hash`.
2. Check out the approved commit without changes. `pilot.ps1` and `build-handoff.sh` stop otherwise.
3. Choose a private folder outside Git for the keys, `$keys` below.
4. Read the price list again. The two prices in `pilot.ps1` are of 25 December 2026.

## Run

Windows PowerShell 5.1 with the Azure CLI signed in, and Git Bash for the `.sh` files.

~~~powershell
.\pilot.ps1 -Step Check
.\pilot.ps1 -Step Rules -Approval $approval -ApprovalSha256 $sha
.\pilot.ps1 -Step Machine -Approval $approval -ApprovalSha256 $sha -KeyFolder $keys
.\deadline-task.ps1 -KeyFolder $keys
~~~

`-Step Rules` records the use of the approval in a file beside it. A second run needs a new approval. The deadline is written on the resource group.

Build the bundle, copy it to the machine and install it. The first connection already checks the key of the machine, because `pilot.ps1` made it.

~~~bash
./build-handoff.sh "$approval" "$catalog" "$new_folder"
scp -r -i "$keys/operator-key" -o UserKnownHostsFile="$keys/known_hosts" "$new_folder" "ragoperator@[$address]:handoff"
ssh -i "$keys/operator-key" -o UserKnownHostsFile="$keys/known_hosts" "ragoperator@$address" "sudo sh handoff/bootstrap.sh handoff"
~~~

The installation has worked only if the last line is `BOOTSTRAP_COMPLETE installed, started and answering` and the exit code is 0. Otherwise the last line starts with `BOOTSTRAP_FAILED` and says why. `sudo sh handoff/accept.sh before`, a restart of the machine and `sudo sh handoff/accept.sh after` test it as a whole.

For Microsoft sign-in: `entra-app.sh "$keys"` makes an app registration without any permission, secret or public client, for assigned users only. Copy the five files of `$keys/entra` to the machine, run `sudo sh /opt/governed-rag/enable-entra.sh DIRECTORY` there, then `pilot.ps1 -Step Lock`, then `accept.sh sign-in`. `open-pilot.ps1 -Keys $keys` opens the tunnel and a separate browser window; it needs the certificate pin that `entra-files.sh` prints, saved as `browser-pin.txt`.

## When something fails

- **The start fails.** `check-release.sh` writes the logs, the states and health of all containers, the Compose settings, the disk and the load of the machine to `/var/log/governed-rag`, readable by root only, before anything is tried again. It keeps the newest 20 files. `governed-rag-recover.timer` then tries again once a minute. To look at any time: `sudo sh /opt/governed-rag/check-release.sh 60`.
- **Stopping.** `sudo systemctl stop governed-rag-private-pilot` stops the release, and the timer leaves it alone.
- **Going back from Microsoft sign-in.** `sudo sh /opt/governed-rag/enable-entra.sh --off`.
- **Going back to another release.** Do not change images on the running machine. Remove the pilot and start again with an approval for the other release. The state of the demonstration is lost; it holds test data only.
- **The machine does not answer over SSH.** The home network may have a new IPv6 prefix. Only the rule `operator-ssh-ipv6` needs the new one.
- **A step of `pilot.ps1` stops.** It names the check that failed. If a machine or a disk may exist, it says to run `-Step Remove`.

## Remove

~~~powershell
.\pilot.ps1 -Step Remove
.\deadline-task.ps1 -Remove
.\pilot.ps1 -Step Costs
~~~

The removal deletes the resource group, the rule definition, the deployment record and the app registration, also from the recycle bin of the directory, and proves that no pilot resource and no disk is left. It must end with `REMOVED`. The Windows task is a fallback 55 minutes before the deadline: it works only while this computer is on or can wake up and the Azure CLI is signed in. Remove the pilot yourself before the deadline.

## Offline checks

`python -m unittest tests.test_student_pilot` compares the templates, the scripts and this description. `rehearsal/rehearse.sh PYTHON` runs the steps of `pilot.ps1` against a stand-in for the Azure CLI, with every refusal. Neither contacts Azure. The templates are the ones that Azure accepted and deployed in December 2026. The scripts were changed afterwards (approval, start check), and those changes have not run in Azure.
