import assert from "node:assert/strict";
import { readFileSync, readdirSync } from "node:fs";
import { test } from "node:test";
import { describeDetails, describeTarget, eventNames } from "./activity-names";

const root = new URL("../../../../", import.meta.url);

test("every event the server writes down has a name", () => {
  const written = new Set<string>();
  const collect = (folder: string, ending: string, pattern: RegExp): void => {
    for (const file of readdirSync(new URL(folder, root))) {
      if (!file.endsWith(ending)) continue;
      for (const [, event] of readFileSync(new URL(folder + file, root), "utf8").matchAll(pattern)) written.add(event!);
    }
  };
  const called = /(?:audit|auditEvent|logOwnStep)\([^;]*?'([a-z_]+\.[a-z_]+)'/g;
  collect("integrations/php/", ".php", called);
  collect("integrations/php/stage/", ".php", called);
  collect("src/media_server/", ".py", /VALUES \(NULL, '([a-z_]+\.[a-z_]+)'/g);
  // The two names of one call: "was there before?" decides between them.
  for (const [, event] of readFileSync(new URL("integrations/php/CatalogActions.php", root), "utf8").matchAll(/'(group\.[a-z]+)'/g)) written.add(event!);
  assert.ok(written.size > 35, `only ${written.size} events were found`);
  const names = eventNames();
  assert.deepEqual([...written].filter((event) => !names[event]).sort(), []);
  assert.deepEqual(Object.keys(names).filter((event) => !written.has(event)).sort(), [], "names of events nobody writes");
});

test("an entry reads as words: names instead of numbers, yes and no, what was and what is", () => {
  const known = { users: [{ id: 7, username: "ola" }], groups: [{ id: 3, name: "Rodzina" }, { id: 4, name: "Goście" }] };
  const entry = {
    id: 1, actor_id: 1, actor_name: "szef", action: "user.update", target_type: "user", target_id: "7", created_at: "2026-01-01T00:00:00Z",
    details: { permission_group_id: { from: 4, to: 3 }, password_changed: false }
  };
  assert.equal(describeTarget(entry, known), "ola");
  assert.equal(describeDetails(entry, known), "grupa: Goście → Rodzina · nowe hasło: nie");
  assert.equal(describeTarget({ ...entry, target_id: "99" }, known), "konto #99");
  assert.equal(describeDetails({ ...entry, details: null }, known), "");
});
