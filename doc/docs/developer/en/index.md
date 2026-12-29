# Development and Contribution Guide

Use this guide when you develop BucketReef, contribute changes, understand its
architecture, maintain CI/releases, or work on project documentation.

## Scope

- Architecture, principles, identity/execution model, and workspace boundaries.
- Backend, frontend, database, API, and implementation reference.
- Local development, testing, and authenticated UI workflows.
- Contribution and AI-assistant guardrails.
- CI/CD, release engineering, and static demo maintenance.
- Product-design and frontend implementation conventions.
- Documentation architecture and maintenance.

This guide is about developing **BucketReef itself**. An application developer
who only needs to provision and use S3 storage should start in the
[Manager guide](/manager/en/) instead.

## Recommended reading order

1. [Architecture overview](architecture/index.md), including its [Principles](architecture/index.md#principles)
2. [AI assistant guidelines](contributing/ai-assistant-guidelines.md)
3. [Identity and execution model](architecture/identity-and-execution.md)
4. [Workspace surface separation](architecture/workspace-surfaces.md)
5. [Product design guidelines](frontend/product-design.md)
6. [Local development](contributing/local-development.md)
7. [Authenticated UI access for AI agents](testing/authenticated-ui-ai-agents.md)
8. [First contribution](contributing/first-contribution.md)
9. [UI theme guidelines](frontend/ui-theme.md)
10. [Docs maintenance](documentation/maintenance.md)

The [static interactive demo](testing/static-demo.md) documents the local simulation,
coverage boundaries, browser tests and release-gated publication.
