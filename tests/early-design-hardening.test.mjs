import assert from "node:assert/strict";
import {readFileSync} from "node:fs";
import vm from "node:vm";
import test from "node:test";

const read = name => readFileSync(new URL(`../src/patient_follow_up_system/web/${name}`, import.meta.url), "utf8");

test("shared password control survives repeated toggles and hides native reveal buttons", () => {
  const sandbox = {window: {}};
  vm.createContext(sandbox);
  vm.runInContext(read("password.js"), sandbox);
  const input = {id: "password", type: "password"};
  const attributes = {};
  const button = {
    setAttribute(key, value) { attributes[key] = value; },
    querySelector() { return null; },
  };
  sandbox.window.AppPassword.bind(input, button);
  for (const expected of ["text", "password", "text", "password"]) {
    button.onclick();
    assert.equal(input.type, expected);
    input.onblur?.();
    assert.equal(input.type, expected);
  }
  const styles = read("password.css");
  assert.match(styles, /::-ms-reveal/);
  assert.match(styles, /::-webkit-credentials-auto-fill-button/);
});

test("account pages use generated usernames and expose password lifecycle actions", () => {
  const adminHtml = read("admin.html");
  const admin = read("admin.js");
  assert.ok(!adminHtml.includes('id="newUsername"'));
  assert.ok(!admin.includes("newUsername"));
  assert.match(admin, /账号已开通：\$\{created\.username\}/);
  assert.match(admin, /\/password/);
  assert.match(read("team.js"), /重置密码/);
  assert.match(read("patient.js"), /AppPassword\.change/);
});

test("patient UI exposes lifecycle, duplicate retention, optimistic locking and QR rotation", () => {
  const profile = read("patient-profile.js");
  const doctor = read("doctor.js");
  assert.match(profile, /base_version:data\.current_version/);
  assert.match(profile, /duplicate_acknowledged:true/);
  assert.match(doctor, /\/lifecycle/);
  assert.match(doctor, /\/intake-link\/rotate/);
  assert.match(read("doctor.html"), /id="rotateInvite"/);
  assert.match(read("intake.js"), /possible_duplicate/);
});
