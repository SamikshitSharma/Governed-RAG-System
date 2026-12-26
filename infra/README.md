# Deployment files

Nothing in this folder may be deployed without a new decision of the project owner on costs, time and known security findings.

| Folder or file | What it is | State |
| --- | --- | --- |
| [student-pilot](student-pilot/README.md) | One small machine and one disk of an Azure for Students subscription, for at most 72 hours | Current. Refuses to create anything without a new single-use approval |
| [private-pilot](private-pilot/README.md) | Earlier private pilot with a larger machine, a second disk and a public IPv4 address | Kept for its host checks, backup and recovery. Its template costs money |
| `main.bicep`, `main.json`, `../deploy.ps1` | First cloud version of the group project with Container Apps, a registry, a key vault and hosted models | Historical. Costs money and has no approval check. Do not run it |

`private-pilot/verify-host.sh`, `check-release.sh`, `backup_archive.py`, `acceptance-workload.py` and the service file are used by both pilots.
