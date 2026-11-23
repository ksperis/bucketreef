import assert from "node:assert/strict";
import { test } from "node:test";
import { assertDeploymentOrder, assertPublication, assertRefreshDeployment } from "./deploy-demo.mjs";
const release = { version: "0.3.0", revision: "a".repeat(40), pipelineId: 100 };
test("bootstrap is one-time; retries of the same revision are allowed", () => {
  assert.doesNotThrow(() => assertDeploymentOrder(null, release, true));
  assert.throws(() => assertDeploymentOrder(null, release, false));
  assert.doesNotThrow(() => assertDeploymentOrder(release, release, true));
  assert.throws(() => assertDeploymentOrder(release, { ...release, revision: "b".repeat(40) }, true));
});
test("older versions, older pipelines and same-version replacements cannot overwrite production", () => {
  assert.throws(() => assertDeploymentOrder(release, { ...release, version: "0.2.9", pipelineId: 101 }, false));
  assert.throws(() => assertDeploymentOrder(release, { ...release, version: "0.3.1", pipelineId: 99 }, false));
  assert.throws(() => assertDeploymentOrder(release, { ...release, revision: "b".repeat(40), pipelineId: 101 }, false));
  assert.doesNotThrow(() => assertDeploymentOrder(release, { ...release, version: "0.3.1", revision: "b".repeat(40), pipelineId: 101 }, false));
});
test("recovery deploys the published source artifact with distinct orchestration identity", () => {
  const sha = "b".repeat(40);
  const plan = { profile: "resume-release", sha };
  const proof = { schema: 2, sha: release.revision, version: release.version, orchestration_sha: sha };
  assert.doesNotThrow(() => assertPublication(plan, release, proof, sha));
  assert.throws(() => assertPublication(plan, release, null, sha));
  assert.throws(() => assertPublication(plan, { ...release, revision: sha }, proof, sha));
  assert.throws(() => assertPublication({ ...plan, profile: "qualify" }, release, proof, sha));
  assert.throws(() => assertPublication(plan, release, { ...proof, orchestration_sha: release.revision }, sha));
});

test("refresh uses a tested artifact from the same pipeline revision", () => {
  const plan = { profile: "refresh-demo", sha: release.revision };
  assert.doesNotThrow(() => assertPublication(plan, release, null, release.revision));
  assert.throws(() => assertPublication(plan, release, null, "b".repeat(40)), /orchestration/);
  assert.throws(() => assertPublication(plan, { ...release, revision: "b".repeat(40) }, null, release.revision), /artifact/);
});

test("refresh advances the same version on current main and allows a retry", () => {
  const current = { ...release, revision: "b".repeat(40), pipelineId: 101 };
  const context = {
    mainSha: current.revision,
    pipelineId: current.pipelineId,
    isAncestor: (ancestor, descendant) => ancestor === release.revision && descendant === current.revision,
  };
  assert.doesNotThrow(() => assertRefreshDeployment(release, current, context));
  assert.doesNotThrow(() => assertRefreshDeployment(current, current, context));
  assert.throws(() => assertRefreshDeployment(null, current, context), /existing/);
  assert.throws(() => assertRefreshDeployment(release, current, { ...context, pipelineId: 102 }), /pipeline/);
  assert.throws(() => assertRefreshDeployment(release, current, { ...context, mainSha: release.revision }), /outdated main/);
  assert.throws(() => assertRefreshDeployment(release, current, { ...context, isAncestor: () => false }), /descend/);
  for (const version of ["0.2.9", "0.3.1"]) {
    assert.throws(() => assertRefreshDeployment(release, { ...current, version }, context), /version/);
  }
  for (const pipelineId of [99, release.pipelineId]) {
    assert.throws(() => assertRefreshDeployment(release, { ...current, pipelineId }, { ...context, pipelineId }), /newer pipeline/);
  }
});
