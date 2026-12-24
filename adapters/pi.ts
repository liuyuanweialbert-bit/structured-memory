// Pi is one adapter only. Do not pass user text on the command line.
import { spawn } from "node:child_process";
import { randomUUID } from "node:crypto";
import { resolve, dirname } from "node:path";
import { fileURLToPath } from "node:url";

export default function (pi: any) {
  const command =
    process.env.SM_BIN ??
    resolve(dirname(fileURLToPath(import.meta.url)), "../sm");
  const auto = process.env.SM_AUTO === "1";
  pi.on("input", async (event: any, ctx: any) => {
    if (!["interactive", "rpc"].includes(event.source))
      return { action: "continue" };
    const text = event.text.trim();
    if (/^(私[:：]|\/private(?:\s|$)|\[private\])/i.test(text))
      return { action: "continue" };
    const explicit =
      /^(记[:：]|\/(?:memory|记忆)(?:\s|$)|\/skill:memory-record(?:\s|$)|\$memory-record(?:\s|$))/i.test(
        text,
      );
    if (!text || (!explicit && (!auto || /^[!/]/.test(text))))
      return { action: "continue" };
    const payload = JSON.stringify({
      hook_event_name: "UserPromptSubmit",
      prompt: text,
      prompt_id: randomUUID(),
      session_id: ctx.sessionManager.getSessionId(),
    });
    const run = new Promise<string>((resolve, reject) => {
      const child = spawn(
        command,
        ["hook", "pi", ...(auto ? ["--auto"] : [])],
        { stdio: ["pipe", "pipe", "ignore"] },
      );
      let out = "";
      child.stdout.on("data", (chunk) => (out += chunk));
      child.on("error", reject);
      child.stdin.on("error", reject);
      child.on("close", (code) =>
        code === 0 ? resolve(out) : reject(new Error("capture failed")),
      );
      child.stdin.end(payload);
    });
    try {
      const out = await run;
      if (explicit) ctx.ui.notify(JSON.parse(out).reason, "info");
    } catch {
      ctx.ui.notify("记忆服务异常，请检查 sm status", "error");
    }
    return { action: explicit ? "handled" : "continue" };
  });
}
