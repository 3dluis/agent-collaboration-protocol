---
name: acp-resource-lock-manager
description: Manage cooperative resource leases and fencing tokens.
---
# ACP Resource Lock Manager
Acquire a lock before modifying shared resources. Record its fence and renew before expiry. Release with the same fence. Acquire multiple resources in sorted order. Locks are cooperative and do not enforce filesystem writes.
