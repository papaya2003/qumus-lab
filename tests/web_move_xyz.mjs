// Run with Node: node tests/web_move_xyz.mjs. All HTTP, UI and device effects are stubbed.
import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import vm from "node:vm";

const source = await readFile(new URL("../qumus_lab/web/app.js", import.meta.url), "utf8");
new vm.Script(source); // Parse the entire browser script, including the Move button wiring.
const start = source.indexOf("async function moveEdited(");
const end = source.indexOf("\nfunction renderMotion(", start);
assert(start >= 0 && end > start);

async function scenario({kind = "arm", edits = {x: "0", y: "230"}, result = "ok", pose = {x_mm: -163, y_mm: 163, z_mm: 95}} = {}) {
  const sent = [], errors = [];
  const rows = Object.fromEntries(["x", "y", "z"].map(axis => {
    const classes = new Set(axis in edits ? ["dirty"] : []);
    return [axis, {inp: {value: edits[axis] ?? String(pose[`${axis}_mm`] ?? ""), classList: {
      contains: c => classes.has(c), remove: c => classes.delete(c)
    }}}];
  }));
  const ui = {kind, id: kind === "arm" ? "arm_left" : "sample_stage", rows, go: {dataset: {}}};
  const context = vm.createContext({
    modules: {exfoliation: {state: {devices: {[ui.id]: pose}}}},
    canRun: () => ({ok: true}), axisKey: (_kind, axis) => `${axis}_mm`, axisUnit: () => "mm",
    fmt: String, devMode: false, confirm: () => true, refreshGuards: () => {}, renderMotion: () => {},
    flash: (_mod, message) => errors.push(message),
    send: async (_mod, action, params) => {sent.push({action, ...params}); return {status: 202, data: {command_id: "test"}};},
    waitDone: async () => ({result, message: result === "ok" ? "" : "controller refused target"})
  });
  vm.runInContext(source.slice(start, end), context);
  await context.moveEdited("exfoliation", ui);
  return {sent: JSON.parse(JSON.stringify(sent)), errors, ui};
}

let tests = 0;
{
  const {sent, ui} = await scenario();
  assert.deepEqual(sent, [{action: "move_xyz", device: "arm_left", x: 0, y: 230, z: 95}]);
  assert.equal(ui.rows.x.inp.classList.contains("dirty"), false);
  assert.equal(ui.rows.y.inp.classList.contains("dirty"), false);
  tests++;
}
{
  const {sent} = await scenario({edits: {z: "94.5"}});
  assert.deepEqual(sent, [{action: "move_xyz", device: "arm_left", x: -163, y: 163, z: 94.5}]);
  tests++;
}
{
  const {sent, errors, ui} = await scenario({result: "failed"});
  assert.equal(sent.length, 1);
  assert.equal(ui.rows.x.inp.value, "0");
  assert(ui.rows.x.inp.classList.contains("dirty"));
  assert(ui.rows.y.inp.classList.contains("dirty"));
  assert.equal(ui.moving, false);
  assert.equal(errors.length, 1);
  tests++;
}
{
  const {sent, errors} = await scenario({pose: {x_mm: -163, y_mm: 163, z_mm: null}});
  assert.equal(sent.length, 0);
  assert.match(errors[0], /z position unknown/);
  tests++;
}
{
  const {sent} = await scenario({kind: "stage"});
  assert.deepEqual(sent, [
    {action: "move_axis", device: "sample_stage", axis: "x", target: 0},
    {action: "move_axis", device: "sample_stage", axis: "y", target: 230}
  ]);
  tests++;
}
{
  const {sent} = await scenario({edits: {}});
  assert.equal(sent.length, 0);
  tests++;
}
export const result = `${tests} dashboard motion tests passed`;
