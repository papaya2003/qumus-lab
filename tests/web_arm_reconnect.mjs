// All UI, HTTP and instrument effects are stubbed; no real ports or browser sessions are used.
import assert from "node:assert/strict";
import {readFile} from "node:fs/promises";
import vm from "node:vm";

const source = await readFile(new URL("../qumus_lab/web/app.js", import.meta.url), "utf8");
new vm.Script(source);
const guards = source.slice(source.indexOf("function canRun("), source.indexOf("/* Plain words"));
const resume = source.slice(source.indexOf("function resetEdits("), source.indexOf("/* Arms send one coordinated"));
assert(guards.includes("allowed_when_locked") && resume.includes("async function resumeArm("));

async function scenario({confirm = true, locked = true, busy = false, result = "ok", status = 202, throws = false, twice = false} = {}) {
  const sent = [], flashes = [];
  let confirmations = 0, waits = 0;
  const state = {locked, busy, devices: {arm_right: {x_mm: 4.58, y_mm: 229.55, z_mm: 136.51}}};
  const m = {state, describe: {commands: {
    reconnect_arm: {allowed_when_locked: true, any_client: true},
    move_xyz: {motion: true, any_client: false}
  }}};
  const ui = {id: "arm_right", rows: Object.fromEntries(["x", "y", "z", "nozzle"].map(a => {
    const classes = new Set(["dirty"]);
    return [a, {inp: {value: "old target", classList: {remove: c => classes.delete(c), contains: c => classes.has(c)}}}];
  })), resumeButton: {dataset: {}}, pointSelect: {value: "arm_right.right_chip_1"}};
  const context = vm.createContext({modules: {stacking: m}, iHoldLease: () => false,
    confirm: () => {confirmations++; return confirm;}, releaseHold: () => {}, refreshGuards: () => {},
    renderMotion: (_m, _mod, u, pose) => {u.displayed = pose;},
    flash: (_mod, message) => flashes.push(message),
    send: async (_mod, action, params) => {
      sent.push({action, ...params});
      if (throws) throw new Error("connection lost");
      return {status, data: {command_id: "reconnect"}};
    },
    waitDone: async () => {waits++; return {result, message: result === "ok" ? "" : "position query failed"};}
  });
  vm.runInContext(guards + resume, context);
  if (twice) await Promise.all([context.resumeArm("stacking", ui), context.resumeArm("stacking", ui)]);
  else await context.resumeArm("stacking", ui);
  return {sent: JSON.parse(JSON.stringify(sent)), flashes, ui, state, confirmations, waits, context, m};
}

let tests = 0;
{
  const r = await scenario();
  assert.deepEqual(r.sent, [{action: "reconnect_arm", device: "arm_right", confirmed_stopped: true}]);
  assert.equal(r.state.locked, true);
  assert.equal(r.context.canRun(r.m, "move_xyz").ok, false);
  assert.match(r.flashes[0], /Fault lock remains/);
  assert.equal(r.ui.pointSelect.value, "");
  for (const row of Object.values(r.ui.rows)) {
    assert.equal(row.inp.value, "");
    assert.equal(row.inp.classList.contains("dirty"), false);
  }
  assert.equal(r.ui.displayed.x_mm, 4.58);
  assert.equal(r.ui.resuming, false);
  assert.equal(r.ui.resumeButton.dataset.busy, undefined);
  tests++;
}
{
  const r = await scenario({confirm: false});
  assert.equal(r.sent.length, 0);
  assert.equal(r.ui.rows.x.inp.value, "old target");
  assert.equal(r.ui.pointSelect.value, "arm_right.right_chip_1");
  tests++;
}
{
  const r = await scenario({busy: true});
  assert.equal(r.sent.length, 0);
  assert.equal(r.confirmations, 0);
  tests++;
}
{
  const r = await scenario({result: "failed"});
  assert.equal(r.sent.length, 1);
  assert.equal(r.state.locked, true);
  assert.match(r.flashes[0], /no move retried/);
  assert.equal(r.ui.resuming, false);
  tests++;
}
{
  const r = await scenario({status: 409});
  assert.equal(r.sent.length, 1);
  assert.equal(r.waits, 0);
  assert.equal(r.ui.resuming, false);
  tests++;
}
{
  const r = await scenario({throws: true});
  assert.equal(r.sent.length, 1);
  assert.match(r.flashes[0], /not confirmed/);
  assert.equal(r.ui.resuming, false);
  tests++;
}
{
  const r = await scenario({locked: false, twice: true});
  assert.equal(r.sent.length, 1);
  assert.equal(r.confirmations, 1);
  assert.match(r.flashes[0], /No move sent/);
  tests++;
}
export const result = `${tests} dashboard reconnection tests passed`;
