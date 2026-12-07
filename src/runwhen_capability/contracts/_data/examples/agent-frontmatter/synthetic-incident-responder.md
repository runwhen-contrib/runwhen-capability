---
# source: synthetic (agent-package INTERFACE 1.1); an agent that triages incidents and may comment on them
title: Incident responder
description: Triage new incidents and add a work note with the findings.
prompt: append
models: { primary: reasoning, helpers: fast }
connections: [servicenow-prod, prod-cluster]
skills: { exclude: [kubectl-exec] }
writes_without_approval: ["servicenow:servicenow-base/add-work-note"]
settings: { servicenow-prod: { assignmentGroup: DB-Ops } }
---
Triage the incident: read the linked resources and report the likely cause.
