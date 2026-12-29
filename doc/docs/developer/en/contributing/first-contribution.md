# First Contribution

Use this page when you are preparing your first code or documentation change.

## Development setup

1. Read [Architecture overview](../architecture/index.md) (including its [Principles](../architecture/index.md#principles)) and [Identity and execution model](../architecture/identity-and-execution.md).
2. Start backend and frontend using [Local development](local-development.md).
3. Keep `/admin`, `/manager`, `/portal`, `/browser`, `/ceph-admin`, `/storage-ops`, and `/organization` vocabulary separate.
4. For UI changes, read [Product design guidelines](../frontend/product-design.md), [Workspace surface separation](../architecture/workspace-surfaces.md), and [UI theme guidelines](../frontend/ui-theme.md).

## Pull request validation

Open the PR checks on GitHub to follow validation, including from a fork. The
`CI / required` result summarizes the expected checks; individual runs expose logs
and downloadable reports. No access to private GitLab or Ceph credentials is
needed. See [CI/CD](ci-cd.md) to understand selection and reproduce a command.
Use the Node version in `frontend/.node-version`.

## Change checklist

| Change type | Read first | Minimum validation |
|---|---|---|
| Backend route/service | Backend architecture, identity model, API reference | Targeted pytest and explicit error-case check. |
| Frontend workspace page | Product design guidelines, workspace separation | Typecheck, focused Vitest, and browser smoke when route rendering matters. |
| Portal behavior | Workspace separation, Portal user docs | Portal tests plus storage-space permission reasoning. |
| Ops behavior | Ops configuration and security pages | MkDocs strict build and deployment command review. |
| Documentation | Docs maintenance | MkDocs strict build and screenshot check for user pages. |

## Local validation

Run the shared validation commands from [Local development](local-development.md#validation-commands):
backend tests, frontend tests, browser E2E, docs build, and the screenshot
check.

## Common mistakes

- Treating UI role as storage permission.
- Mixing S3 accounts and S3 connections.
- Adding Portal IAM concepts to user-facing Portal copy.
- Changing a route without updating the [documentation coverage table](../documentation/maintenance.md#coverage-expectations).
- Relying on typecheck alone for a route that can fail at runtime.

## Related pages

- [Local development](local-development.md)
- [Contributing](index.md)
- [Docs maintenance](../documentation/maintenance.md)
- [AI assistant guidelines](ai-assistant-guidelines.md)
