"use strict";

const path = require("path");

const WIKILINK_RE = /(!?)\[\[([^\]\n]+?)\]\]/g;
const MD_LINK_RE = /(!?)\[([^\]\n]*)\]\(([^)\n]+)\)/g;

function normalizeVaultPath(value) {
  return String(value || "")
    .replace(/\\/g, "/")
    .replace(/^\/+/, "")
    .split("/")
    .filter(Boolean)
    .join("/");
}

function sanitizeStem(value) {
  const cleaned = String(value || "")
    .replace(/\.[^/.]+$/, "")
    .replace(/[<>:"/\\|?*\x00-\x1f]/g, " ")
    .replace(/\s+/g, " ")
    .trim();
  return cleaned || "Attachment";
}

function extensionOf(vaultPath) {
  return path.posix.extname(vaultPath).toLowerCase();
}

function isExternalTarget(target) {
  return /^(https?:|data:|mailto:|#)/i.test(target);
}

function splitWikiTarget(rawTarget) {
  const aliasIndex = rawTarget.indexOf("|");
  const targetPart = aliasIndex === -1 ? rawTarget : rawTarget.slice(0, aliasIndex);
  const aliasPart = aliasIndex === -1 ? "" : rawTarget.slice(aliasIndex + 1);
  const hashIndex = targetPart.indexOf("#");
  return {
    pathPart: hashIndex === -1 ? targetPart : targetPart.slice(0, hashIndex),
    subpath: hashIndex === -1 ? "" : targetPart.slice(hashIndex),
    alias: aliasPart,
  };
}

function parseMarkdownTarget(rawTarget) {
  const trimmed = rawTarget.trim();
  if (trimmed.startsWith("<") && trimmed.endsWith(">")) {
    return trimmed.slice(1, -1);
  }
  return trimmed;
}

function relativeVaultPath(fromNotePath, toFilePath) {
  const fromDir = path.posix.dirname(fromNotePath);
  let rel = path.posix.relative(fromDir, toFilePath);
  if (!rel || rel === "") {
    rel = path.posix.basename(toFilePath);
  }
  return rel.replace(/\\/g, "/");
}

function extractReferences(noteText) {
  const references = [];

  for (const match of noteText.matchAll(WIKILINK_RE)) {
    const fullMatch = match[0];
    const marker = match[1];
    const rawTarget = match[2];
    const target = splitWikiTarget(rawTarget);
    references.push({
      type: "wikilink",
      embed: marker === "!",
      start: match.index,
      end: match.index + fullMatch.length,
      fullMatch,
      rawTarget,
      targetPath: target.pathPart.trim(),
      alias: target.alias,
      subpath: target.subpath,
    });
  }

  for (const match of noteText.matchAll(MD_LINK_RE)) {
    const fullMatch = match[0];
    const marker = match[1];
    const altText = match[2];
    const rawTarget = match[3];
    references.push({
      type: "markdown",
      embed: marker === "!",
      start: match.index,
      end: match.index + fullMatch.length,
      fullMatch,
      altText,
      rawTarget,
      targetPath: parseMarkdownTarget(rawTarget),
    });
  }

  return references.sort((a, b) => a.start - b.start);
}

function resolveReference(reference, notePath, filesByPath, filesByBasename) {
  const rawTarget = reference.targetPath.trim();
  if (!rawTarget || isExternalTarget(rawTarget)) {
    return { ok: false, reason: "external-or-empty" };
  }

  const cleanTarget = normalizeVaultPath(decodeURIComponent(rawTarget));

  if (reference.type === "markdown") {
    const resolved = normalizeVaultPath(path.posix.normalize(path.posix.join(path.posix.dirname(notePath), cleanTarget)));
    if (!filesByPath.has(resolved)) {
      return { ok: false, reason: "missing-file", target: rawTarget };
    }
    return { ok: true, filePath: resolved };
  }

  const ext = extensionOf(cleanTarget);
  if (!ext) {
    return { ok: false, reason: "wikilink-without-extension", target: rawTarget };
  }

  if (cleanTarget.includes("/")) {
    const candidate = filesByPath.has(cleanTarget)
      ? cleanTarget
      : normalizeVaultPath(path.posix.join(path.posix.dirname(notePath), cleanTarget));
    if (!filesByPath.has(candidate)) {
      return { ok: false, reason: "missing-file", target: rawTarget };
    }
    return { ok: true, filePath: candidate };
  }

  const matches = filesByBasename.get(path.posix.basename(cleanTarget)) || [];
  if (matches.length === 1) {
    return { ok: true, filePath: matches[0] };
  }
  if (matches.length > 1) {
    return { ok: false, reason: "ambiguous-basename", target: rawTarget, matches };
  }
  return { ok: false, reason: "missing-file", target: rawTarget };
}

function buildReplacement(reference, notePath, newFilePath) {
  const relPath = relativeVaultPath(notePath, newFilePath);
  if (reference.type === "wikilink") {
    const alias = reference.alias ? `|${reference.alias}` : "";
    const subpath = reference.subpath || "";
    const embed = reference.embed ? "!" : "";
    return `${embed}[[${relPath}${subpath}${alias}]]`;
  }

  const embed = reference.embed ? "!" : "";
  return `${embed}[${reference.altText}](${relPath})`;
}

function makeUniqueName(dirPath, desiredStem, ext, takenPaths, filesByPath) {
  let attempt = 1;
  let candidateName = `${desiredStem}${ext}`;
  let candidatePath = normalizeVaultPath(path.posix.join(dirPath, candidateName));

  while (takenPaths.has(candidatePath) || filesByPath.has(candidatePath)) {
    attempt += 1;
    candidateName = `${desiredStem} (${attempt})${ext}`;
    candidatePath = normalizeVaultPath(path.posix.join(dirPath, candidateName));
  }

  return candidatePath;
}

function buildUpdatedNote(noteText, replacements) {
  let cursor = 0;
  let output = "";
  for (const item of replacements) {
    output += noteText.slice(cursor, item.start);
    output += item.replacement;
    cursor = item.end;
  }
  output += noteText.slice(cursor);
  return output;
}

function planRenameOperation({ notePath, noteText, vaultFiles }) {
  const normalizedNotePath = normalizeVaultPath(notePath);
  const references = extractReferences(noteText);
  const filesByPath = new Map();
  const filesByBasename = new Map();

  for (const file of vaultFiles) {
    const filePath = normalizeVaultPath(file.path);
    filesByPath.set(filePath, file);
    const base = path.posix.basename(filePath);
    const existing = filesByBasename.get(base) || [];
    existing.push(filePath);
    filesByBasename.set(base, existing);
  }

  const safeRefs = [];
  const skipped = [];
  const fileRefMap = new Map();

  for (const reference of references) {
    const resolved = resolveReference(reference, normalizedNotePath, filesByPath, filesByBasename);
    if (!resolved.ok) {
      skipped.push({
        reference: reference.fullMatch,
        reason: resolved.reason,
        target: resolved.target || reference.targetPath,
        matches: resolved.matches || [],
      });
      continue;
    }

    const filePath = resolved.filePath;
    if (extensionOf(filePath) === ".md") {
      skipped.push({
        reference: reference.fullMatch,
        reason: "markdown-file-link",
        target: filePath,
      });
      continue;
    }

    safeRefs.push({ ...reference, filePath });
    const current = fileRefMap.get(filePath) || [];
    current.push(reference);
    fileRefMap.set(filePath, current);
  }

  if (fileRefMap.size === 0) {
    return {
      notePath: normalizedNotePath,
      noteText,
      updates: [],
      skipped,
      renamedFiles: [],
      undoLog: null,
    };
  }

  const noteStem = sanitizeStem(path.posix.basename(normalizedNotePath));
  const takenPaths = new Set();
  const renameEntries = [];
  const fileTargets = new Map();
  const totalFiles = fileRefMap.size;
  let index = 1;

  for (const sourcePath of fileRefMap.keys()) {
    const fileDir = path.posix.dirname(sourcePath);
    const ext = extensionOf(sourcePath);
    const suffix = totalFiles === 1 ? "Attachment" : String(index).padStart(2, "0");
    const desiredStem = totalFiles === 1 ? `${noteStem} - Attachment` : `${noteStem} - ${suffix}`;
    const targetPath = makeUniqueName(fileDir, desiredStem, ext, takenPaths, filesByPath);
    takenPaths.add(targetPath);
    fileTargets.set(sourcePath, targetPath);
    renameEntries.push({
      from: sourcePath,
      to: targetPath,
    });
    index += 1;
  }

  const replacements = [];
  for (const reference of safeRefs) {
    const targetPath = fileTargets.get(reference.filePath);
    replacements.push({
      start: reference.start,
      end: reference.end,
      replacement: buildReplacement(reference, normalizedNotePath, targetPath),
    });
  }

  const updatedNoteText = buildUpdatedNote(noteText, replacements);
  return {
    notePath: normalizedNotePath,
    noteText,
    updatedNoteText,
    updates: replacements,
    skipped,
    renamedFiles: renameEntries,
    undoLog: {
      createdAt: new Date().toISOString(),
      notePath: normalizedNotePath,
      renamedFiles: renameEntries,
      skipped,
    },
  };
}

async function applyRenamePlan(plan, adapter) {
  const performed = [];
  try {
    for (const rename of plan.renamedFiles) {
      await adapter.renameFile(rename.from, rename.to);
      performed.push(rename);
    }
    await adapter.writeNote(plan.notePath, plan.updatedNoteText);
    return {
      renamedCount: plan.renamedFiles.length,
      skippedCount: plan.skipped.length,
      undoLog: plan.undoLog,
    };
  } catch (error) {
    for (const rename of performed.reverse()) {
      try {
        await adapter.renameFile(rename.to, rename.from);
      } catch (rollbackError) {
        // Preserve the original failure; the plugin will surface the broken rollback state.
        error.rollbackError = rollbackError;
      }
    }
    throw error;
  }
}

module.exports = {
  applyRenamePlan,
  extractReferences,
  planRenameOperation,
  relativeVaultPath,
  sanitizeStem,
};
