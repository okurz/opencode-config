import { execFile } from "node:child_process";
import { fileURLToPath } from "node:url";

const SCRIPT = fileURLToPath(new URL("../tools/gemini_delegate.py", import.meta.url));
const DIFF_LIMIT = 8000;
const INPUT = {
  type: "object",
  properties: {
    task: { type: "string", description: "The complete task or question for Gemini in one message" },
    model: { type: "string", description: "Gemini model, e.g. gemini-3-flash-preview" },
  },
  required: ["task"],
  additionalProperties: false,
};

function runScript(argv) {
  return new Promise((resolve, reject) => {
    execFile("python3", argv, { timeout: 660000, maxBuffer: 16 << 20 }, (error, stdout, stderr) => {
      if (error) {
        reject(new Error((stderr || stdout || error.message).trim().slice(0, 800)));
        return;
      }
      try {
        resolve(JSON.parse(stdout));
      } catch {
        reject(new Error(`gemini_delegate returned no JSON: ${String(stdout).trim().slice(0, 300)}`));
      }
    });
  });
}

function render(answer) {
  const edits = answer.edits;
  if (!edits) return answer.response;
  if (!edits.diff) return `${answer.response}\n\nNo file changes.`;
  const diff =
    edits.diff.length > DIFF_LIMIT
      ? `${edits.diff.slice(0, DIFF_LIMIT)}\n[diff truncated, full patch: ${edits.patch}]`
      : edits.diff;
  return `${answer.response}\n\nThe checkout is untouched; the turn ran in a throwaway worktree.\nPatch: ${edits.patch}\n\n${diff}`;
}

function delegate(directory, allowEdits) {
  return async (args, context) => {
    const argv = [SCRIPT, "--task", args.task, "--session-key", context.sessionID, "--cwd", directory];
    if (args.model) argv.push("--model", args.model);
    if (allowEdits) argv.push("--allow-edits");
    const answer = await runScript(argv);
    return {
      content: render(answer),
      metadata: { model: answer.model, sessionID: answer.session_id, resumed: answer.resumed },
    };
  };
}

export default {
  id: "gemini.delegate",
  async setup(context) {
    const directory = context.location.directory;
    await context.tool.transform((tools) => {
      tools.add({
        name: "gemini_delegate",
        description:
          "Delegate a self-contained task to the official Gemini CLI (read-only, Code Assist seat quota). " +
          "The Gemini session follows this opencode session, so follow-ups keep their context. " +
          "Returns Gemini's answer as text and never edits files.",
        input: INPUT,
        options: { permission: "gemini_delegate" },
        execute: delegate(directory, false),
      });
      tools.add({
        name: "gemini_delegate_edit",
        description:
          "Delegate a self-contained task to the official Gemini CLI which may edit files. The turn runs " +
          "in a throwaway git worktree starting at HEAD, never in the checkout, and the resulting diff is " +
          "returned for review. Nothing is committed or merged.",
        input: INPUT,
        options: { permission: "gemini_delegate_edit" },
        execute: delegate(directory, true),
      });
    });
  },
};
