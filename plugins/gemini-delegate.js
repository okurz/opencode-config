import { execFile } from "node:child_process";
import { fileURLToPath } from "node:url";
import { tool } from "@opencode-ai/plugin";

const SCRIPT = fileURLToPath(new URL("../tools/gemini_delegate.py", import.meta.url));

function run(args, context) {
  const argv = [SCRIPT, "--task", args.task, "--session-key", context.sessionID, "--cwd", context.directory];
  if (args.model) argv.push("--model", args.model);
  return new Promise((resolve, reject) => {
    execFile("python3", argv, { timeout: 660000, maxBuffer: 16 << 20 }, (error, stdout, stderr) => {
      if (error) {
        reject(new Error((stderr || stdout || error.message).trim().slice(0, 800)));
        return;
      }
      resolve(stdout);
    });
  });
}

export const GeminiDelegatePlugin = async () => ({
  tool: {
    gemini_delegate: tool({
      description:
        "Delegate a self-contained task to the official Gemini CLI (read-only, Code Assist seat quota). " +
        "The Gemini session follows this opencode session, so follow-ups keep their context. " +
        "Returns Gemini's answer as text; it never edits files.",
      args: {
        task: tool.schema.string().describe("The complete task or question for Gemini in one message"),
        model: tool.schema.string().optional().describe("Gemini model, e.g. gemini-3-flash-preview"),
      },
      async execute(args, context) {
        const stdout = await run(args, context);
        let answer;
        try {
          answer = JSON.parse(stdout);
        } catch {
          throw new Error(`gemini_delegate returned no JSON: ${String(stdout).trim().slice(0, 300)}`);
        }
        context.metadata({ title: `gemini_delegate ${answer.model ?? "default"}` });
        return {
          output: answer.response,
          metadata: { model: answer.model, sessionID: answer.session_id, resumed: answer.resumed },
        };
      },
    }),
  },
});
