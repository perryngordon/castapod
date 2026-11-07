import { Type } from "typebox";
import { defineToolPlugin } from "openclaw/plugin-sdk/tool-plugin";

// Deterministic slash-command dispatch for Castapod's chat-triggered actions
// (episode production, recipe/how-to shows, Morse quiz/train). These used to
// rely on the "main" chat model (llama-3.2-3b-instruct) correctly inferring,
// from free-form prose against TOOLS.md's dense multi-service instructions,
// that it should call web_fetch against the right local endpoint. That
// inference was unreliable in practice (e.g. "quiz me on Morse letters" got
// answered with a hallucinated fake quiz instead of ever touching the real
// Morse server). This tool removes the model's judgment call entirely for the
// well-defined trigger commands below: a slash command routes straight here
// via each skill's `command-dispatch: tool`, with no model involvement.

const PRODUCTION_BASE = "http://localhost:8765";
const MORSE_BASE = "http://localhost:8766";
const EPISODE_WEBHOOK = "http://localhost:5678/webhook/produce-next-episode";

// Long-running production endpoints (10-20 min) hold the HTTP connection
// open for the full run and notify Matrix directly when done, independent of
// whether this request is still listening -- so a short client-side timeout
// here just confirms the server accepted the job, it doesn't need the full
// response.
const KICKOFF_TIMEOUT_MS = 8_000;
const QUICK_TIMEOUT_MS = 15_000;

async function fetchWithTimeout(url: string, init: RequestInit, timeoutMs: number) {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs);
  try {
    return await fetch(url, { ...init, signal: controller.signal });
  } finally {
    clearTimeout(timer);
  }
}

async function kickOff(url: string, init: RequestInit, startedMessage: string) {
  try {
    const resp = await fetchWithTimeout(url, init, KICKOFF_TIMEOUT_MS);
    if (!resp.ok) {
      const body = await resp.text().catch(() => "");
      return { ok: false, message: `Request failed (HTTP ${resp.status}): ${body.slice(0, 300)}` };
    }
    return { ok: true, message: startedMessage };
  } catch (err) {
    if (err instanceof Error && err.name === "AbortError") {
      // Expected for a long-running job -- the server accepted the
      // connection and is still working; it'll notify this room when done.
      return { ok: true, message: startedMessage };
    }
    return {
      ok: false,
      message: `Couldn't reach ${new URL(url).host} -- is the server running? (${String(err)})`,
    };
  }
}

async function quickCall(url: string, init: RequestInit) {
  try {
    const resp = await fetchWithTimeout(url, init, QUICK_TIMEOUT_MS);
    const body = await resp.text().catch(() => "");
    if (!resp.ok) {
      return { ok: false, message: `Request failed (HTTP ${resp.status}): ${body.slice(0, 300)}` };
    }
    return { ok: true, message: body || "Done." };
  } catch (err) {
    return {
      ok: false,
      message: `Couldn't reach ${new URL(url).host} -- is the server running? (${String(err)})`,
    };
  }
}

export default defineToolPlugin({
  id: "castapod-triggers",
  name: "Castapod Triggers",
  description: "Deterministic slash-command dispatch for Castapod's podcast/recipe/how-to/Morse trigger endpoints.",
  tools: (tool) => [
    tool({
      name: "castapod_dispatch",
      label: "Castapod Trigger Dispatch",
      description:
        "Dispatches a Castapod trigger slash command directly to its local HTTP endpoint, with no model reasoning involved.",
      parameters: Type.Object({
        command: Type.String({ description: "Raw argument string after the slash command." }),
        commandName: Type.String({ description: "The slash command name that was invoked." }),
      }),
      async execute({ command, commandName }) {
        const arg = command.trim();
        switch (commandName) {
          case "episode-now":
            return kickOff(
              EPISODE_WEBHOOK,
              { method: "GET" },
              "Kicked off the next curriculum episode -- this takes 10-20 minutes, I'll post here when it's done (or if it needs review).",
            );

          case "recipe": {
            if (!arg) return { ok: false, message: "Usage: /recipe <dish name>" };
            return kickOff(
              `${PRODUCTION_BASE}/recipes/produce`,
              {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({ recipe: arg }),
              },
              `Kicked off a recipe episode for "${arg}" -- this takes 10-20 minutes, I'll post here when it's done (or if it needs review).`,
            );
          }

          case "howto": {
            if (!arg) return { ok: false, message: "Usage: /howto <topic>" };
            return kickOff(
              `${PRODUCTION_BASE}/howto/produce`,
              {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({ topic: arg }),
              },
              `Kicked off a how-to episode on "${arg}" -- this takes 10-20 minutes, I'll post here when it's done (or if it needs review).`,
            );
          }

          case "morse-quiz": {
            const category = arg || undefined;
            return quickCall(`${MORSE_BASE}/morse/quiz`, {
              method: "POST",
              headers: { "Content-Type": "application/json" },
              body: JSON.stringify(category ? { category } : {}),
            });
          }

          case "morse-train": {
            const parts = arg.split(/\s+/).filter(Boolean);
            const body: Record<string, unknown> = {};
            for (const p of parts) {
              if (/^\d+$/.test(p)) body.count = Number(p);
              else body.category = p;
            }
            return quickCall(`${MORSE_BASE}/morse/train`, {
              method: "POST",
              headers: { "Content-Type": "application/json" },
              body: JSON.stringify(body),
            });
          }

          case "morse-answer": {
            if (!arg) return { ok: false, message: "Usage: /morse-answer <your guess>" };
            return quickCall(`${MORSE_BASE}/morse/quiz/grade`, {
              method: "POST",
              headers: { "Content-Type": "application/json" },
              body: JSON.stringify({ response: arg }),
            });
          }

          default:
            return { ok: false, message: `Unknown Castapod trigger command: /${commandName}` };
        }
      },
    }),
  ],
});
