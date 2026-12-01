---
name: acme-base
description: >-
  Acme's own skill. Use `acme-base/check` to confirm a key; `acme-base/discover` lists things.
runwhen:
  role: [permission-check, discovery]
  appliesTo:
    types: [acme/workspace]
  tags: [acme]
---

Body mentions acme-base/check too.
