# Contributing

## Expectations

- Keep IAM-aligned behavior.
- Avoid introducing hidden authorization layers.
- Update documentation when behavior changes.
- Start with [First contribution](first-contribution.md) when you are new to the codebase.

## AI-authored commit messages

AI-authored commits follow the repository Conventional Commit policy.
The [AI Assistant Guidelines](ai-assistant-guidelines.md#git-commits-authored-by-ai-assistants)
define the subject, structured body, breaking-change rules, and validation command.

## Pull request checklist

- clear intent
- tests or verification notes
- migration notes when schema changes
- doc updates for user-visible changes
- security findings reviewed when CI reports secret, dependency, or image vulnerabilities
- any temporary Trivy exception added to `.trivyignore` is justified, time-boxed, and tracked in the MR

## CI and releases

- [Public validation and private CI/CD](ci-cd.md) owns check selection, the
  stable `CI / required` gate, trust boundaries, credentials, Ceph
  qualification, report locations, and external settings. No label authorizes
  private execution of PR code.
- [Release distribution](releases.md) owns image promotion, the registry and
  tag policy, multiarchitecture images, chart OCI publication, standalone
  bundles, distribution gates, and recovery.
- Local validation commands live in
  [Local development](local-development.md#validation-commands).
