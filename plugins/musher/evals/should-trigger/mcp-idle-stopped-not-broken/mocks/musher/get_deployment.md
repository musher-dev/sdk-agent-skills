---
expect:
  deployment_id: "8c0e2a4b-6d8f-4a1c-9e3b-5d7f9a1c3e5b"
---

{
  "metadata": {
    "id": "8c0e2a4b-6d8f-4a1c-9e3b-5d7f9a1c3e5b",
    "organizationId": "0f4e2a6b-7c1d-4e8f-9a3b-5c6d7e8f9a0b",
    "name": "call-log",
    "sourceListingId": null,
    "sourceListingVersion": null,
    "sourceListingSlug": null,
    "sourceListingName": null,
    "sourceListingCategory": null,
    "createdBy": "3a1b2c3d-4e5f-4a6b-8c7d-9e0f1a2b3c4d",
    "createdByApiKeyId": null,
    "createdAt": "2026-12-01T15:20:41Z",
    "updatedAt": "2026-12-02T08:47:12Z",
    "rowVersion": 7
  },
  "spec": {
    "blueprintId": "5e7a9c1d-3f5b-4e7d-9a1c-3e5f7b9d1a3c",
    "blueprintVersion": 1,
    "resolutionId": "8c0e2a4b-6d8f-4a1c-9e3b-5d7f9a1c3e5b",
    "environmentId": null
  },
  "status": {
    "phase": "SUSPENDED",
    "desiredPhase": "SUSPENDED",
    "desiredReason": "IDLE",
    "desiredSetAt": "2026-12-02T08:47:12Z",
    "health": "UNKNOWN",
    "readiness": "NOT_READY",
    "conditions": [],
    "error": null,
    "allowedActions": [
      {
        "action": "SUSPEND",
        "isAllowed": false,
        "reason": "Only an ACTIVE deployment can be suspended."
      },
      {
        "action": "RESUME",
        "isAllowed": true,
        "reason": null
      },
      {
        "action": "TERMINATE",
        "isAllowed": true,
        "reason": null
      },
      {
        "action": "CANCEL",
        "isAllowed": false,
        "reason": "Only a deployment that is still provisioning can be cancelled."
      },
      {
        "action": "RETRY",
        "isAllowed": false,
        "reason": "Only a FAILED deployment can be retried."
      }
    ],
    "progress": {
      "stage": "PROVISIONING_REQUESTED",
      "step": 1,
      "stepCount": 8,
      "isLive": false,
      "isFailed": false,
      "readyComponents": 0,
      "totalComponents": 1,
      "blockingNode": null,
      "reason": "Suspended",
      "message": "The deployment is suspended.",
      "changedAt": "2026-12-02T08:47:12Z",
      "expectedServingBy": null
    },
    "endpoints": [
      {
        "id": "a1c3e5b7-9d1f-4a3c-8e5b-7d9f1a3c5e7b",
        "nodeName": "app",
        "endpointName": "web",
        "publicHostname": "call-log-2m8q.example.com",
        "publicUrl": "call-log-2m8q.example.com",
        "publicScheme": "https",
        "servingStatus": "SERVING",
        "servingStatusReason": null
      }
    ],
    "reason": "The deployment is suspended.",
    "draftedAt": "2026-12-01T15:20:41Z",
    "provisioningRequestedAt": "2026-12-01T15:20:42Z",
    "becameActiveAt": "2026-12-01T15:23:05Z",
    "failedAt": null,
    "suspendedAt": "2026-12-02T08:47:12Z",
    "deletedAt": null
  }
}
