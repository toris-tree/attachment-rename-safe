"use strict";

const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs/promises");
const os = require("node:os");
const path = require("node:path");

const { applyRenamePlan, planRenameOperation } = require("../lib/rename-core");

async function withTempVault(run) {
  const root = await fs.mkdtemp(path.join(os.tmpdir(), "obsidian-rename-safe-"));
  try {
    await run(root);
  } finally {
    await fs.rm(root, { recursive: true, force: true });
  }
}

function filePath(root, vaultPath) {
  return path.join(root, ...vaultPath.split("/"));
}

test("renames safe wikilinks and markdown links in the current note", async () => {
  await withTempVault(async (root) => {
    await fs.mkdir(filePath(root, "assets"), { recursive: true });
    await fs.writeFile(filePath(root, "assets/Pasted image 1.png"), "img");
    await fs.writeFile(filePath(root, "assets/report.pdf"), "pdf");
    const notePath = "Notes/Test Note.md";
    await fs.mkdir(filePath(root, "Notes"), { recursive: true });
    const noteText = [
      "# Test Note",
      "",
      "![[assets/Pasted image 1.png]]",
      "[Report](../assets/report.pdf)",
      "",
    ].join("\n");
    await fs.writeFile(filePath(root, notePath), noteText);

    const plan = planRenameOperation({
      notePath,
      noteText,
      vaultFiles: [
        { path: notePath },
        { path: "assets/Pasted image 1.png" },
        { path: "assets/report.pdf" },
      ],
    });

    assert.equal(plan.renamedFiles.length, 2);
    assert.deepEqual(
      plan.renamedFiles.map((item) => item.to),
      ["assets/Test Note - 01.png", "assets/Test Note - 02.pdf"],
    );

    const result = await applyRenamePlan(plan, {
      renameFile: async (from, to) => {
        await fs.rename(filePath(root, from), filePath(root, to));
      },
      writeNote: async (vaultPath, text) => {
        await fs.writeFile(filePath(root, vaultPath), text);
      },
    });

    assert.equal(result.renamedCount, 2);
    const updated = await fs.readFile(filePath(root, notePath), "utf8");
    assert.match(updated, /!\[\[..\/*assets\/Test Note - 01\.png\]\]/);
    assert.match(updated, /\[Report\]\(\.\.\/assets\/Test Note - 02\.pdf\)/);
  });
});

test("skips ambiguous basename-only wikilinks instead of guessing", () => {
  const noteText = "![[photo.png]]";
  const plan = planRenameOperation({
    notePath: "Notes/Test.md",
    noteText,
    vaultFiles: [
      { path: "Notes/Test.md" },
      { path: "assets/photo.png" },
      { path: "other/photo.png" },
    ],
  });

  assert.equal(plan.renamedFiles.length, 0);
  assert.equal(plan.skipped.length, 1);
  assert.equal(plan.skipped[0].reason, "ambiguous-basename");
});

test("avoids collisions by adding numeric suffixes", () => {
  const plan = planRenameOperation({
    notePath: "Notes/Test.md",
    noteText: "![[assets/source.png]]",
    vaultFiles: [
      { path: "Notes/Test.md" },
      { path: "assets/source.png" },
      { path: "assets/Test - Attachment.png" },
    ],
  });

  assert.equal(plan.renamedFiles.length, 1);
  assert.equal(plan.renamedFiles[0].to, "assets/Test - Attachment (2).png");
});
