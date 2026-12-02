---
# source: synthetic (agent-package INTERFACE 1.1); an agent that triages incidents and may comment on them
title: Incident responder
description: Triage new incidents and add a work note with the findings.
prompt: append
models: { primary: reasoning, helpers: [fast, claude-haiku-4-5] }
connections: [servicenow-prod, prod-cluster]
skills: { exclude: [kubectl-exec] }
writes: ["servicenow:servicenow-base/add-work-note", "workspace:notify/page-oncall"]
writes_require_approval: ["workspace:notify/page-oncall"]
settings: { servicenow-prod: { assignmentGroup: DB-Ops } }
---
Triage the incident: read the linked resources and report the likely cause.
