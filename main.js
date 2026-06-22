"use strict";

const { MarkdownView, Modal, Notice, Plugin, Setting } = require("obsidian");
const { applyRenamePlan, planRenameOperation } = require("./lib/rename-core");

const DEFAULT_DATA = {
  undoHistory: [],
};

class RenamePreviewModal extends Modal {
  constructor(app, plan, onConfirm) {
    super(app);
    this.plan = plan;
    this.onConfirm = onConfirm;
  }

  onOpen() {
    const { contentEl } = this;
    contentEl.empty();

    contentEl.createEl("h2", { text: "Rename attachments in current note" });
    contentEl.createEl("p", {
      text: "Preview the file changes below. Risky or ambiguous links are skipped instead of guessed.",
    });

    if (this.plan.renamedFiles.length > 0) {
      const list = contentEl.createEl("ul");
      for (const rename of this.plan.renamedFiles) {
        const item = list.createEl("li");
        item.createEl("code", { text: rename.from });
        item.appendText(" -> ");
        item.createEl("code", { text: rename.to });
      }
    } else {
      contentEl.createEl("p", { text: "No safe attachment renames were found in this note." });
    }

    if (this.plan.skipped.length > 0) {
      contentEl.createEl("h3", { text: "Skipped" });
      const skippedList = contentEl.createEl("ul");
      for (const skipped of this.plan.skipped) {
        const item = skippedList.createEl("li");
        item.setText(`${skipped.reason}: ${skipped.reference}`);
      }
    }

    new Setting(contentEl)
      .addButton((button) =>
        button
          .setButtonText("Rename")
          .setCta()
          .setDisabled(this.plan.renamedFiles.length === 0)
          .onClick(async () => {
            this.close();
            await this.onConfirm();
          }),
      )
      .addButton((button) =>
        button.setButtonText("Cancel").onClick(() => {
          this.close();
        }),
      );
  }
}

module.exports = class AttachmentRenameSafePlugin extends Plugin {
  async onload() {
    this.data = Object.assign({}, DEFAULT_DATA, await this.loadData());

    this.addCommand({
      id: "rename-current-note-attachments-safe",
      name: "Rename attachments referenced in the current note",
      callback: async () => {
        await this.renameAttachmentsInCurrentNote();
      },
    });
  }

  async renameAttachmentsInCurrentNote() {
    const view = this.app.workspace.getActiveViewOfType(MarkdownView);
    if (!view) {
      new Notice("Open a markdown note first.");
      return;
    }

    const noteFile = view.file;
    if (!noteFile) {
      new Notice("No active note file found.");
      return;
    }

    const noteText = await this.app.vault.cachedRead(noteFile);
    const plan = planRenameOperation({
      notePath: noteFile.path,
      noteText,
      vaultFiles: this.app.vault.getFiles().map((file) => ({ path: file.path })),
    });

    new RenamePreviewModal(this.app, plan, async () => {
      try {
        const result = await applyRenamePlan(plan, {
          renameFile: async (from, to) => {
            const source = this.app.vault.getAbstractFileByPath(from);
            if (!source) {
              throw new Error(`Missing source file: ${from}`);
            }
            await this.app.fileManager.renameFile(source, to);
          },
          writeNote: async (notePath, text) => {
            const file = this.app.vault.getAbstractFileByPath(notePath);
            if (!file) {
              throw new Error(`Missing note file: ${notePath}`);
            }
            await this.app.vault.modify(file, text);
          },
        });

        await this.appendUndoLog(result.undoLog);
        new Notice(`Renamed ${result.renamedCount} attachment(s).`);
      } catch (error) {
        console.error("Attachment Rename Safe failed", error);
        new Notice(`Attachment Rename Safe failed: ${error.message}`);
      }
    }).open();
  }

  async appendUndoLog(entry) {
    if (!entry) {
      return;
    }
    const history = Array.isArray(this.data.undoHistory) ? this.data.undoHistory : [];
    history.unshift(entry);
    this.data.undoHistory = history.slice(0, 20);
    await this.saveData(this.data);
  }
};
