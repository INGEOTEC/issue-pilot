// issue-pilot for opencode: the commands as /issue-pilot/<name>, from the same
// commands/*.md as every other host.
//
// Plain JavaScript on purpose: no TypeScript, no dependency (not even the
// plugin package of opencode), no build step.  The only imports are Node's own
// modules.  And no decision is made here: this file reads, spawns and
// registers.  What a command says is rendered by scripts/opencode_commands.py
// (the same code `./install.sh --opencode` uses), and whether a /issue-pilot/plan
// or /issue-pilot/fix request is refused is decided by hooks/require_request.py.
//
// The toolkit is the directory this file is in the package of: opencode unpacks
// the whole repository (`opencode plugin add git+https://github.com/INGEOTEC/issue-pilot`),
// so scripts/, hooks/ and commands/ are one level above this file.
import { spawnSync } from "node:child_process"
import fs from "node:fs"
import os from "node:os"
import path from "node:path"
import { fileURLToPath } from "node:url"

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..")
const REQUIRE_REQUEST = path.join(ROOT, "hooks", "require_request.py")
const RENDER = path.join(ROOT, "scripts", "opencode_commands.py")

// The commands whose request is checked before the model sees them.
const CHECKED = new Set(["plan", "fix"])
const HOOK_TIMEOUT_MS = 10000
const RENDER_TIMEOUT_MS = 30000

let warned = false

function say(message) {
  console.error(`issue-pilot: ${message}`)
}

// The directory of opencode's configuration, as opencode finds it.
function configDirectory() {
  const base = process.env.XDG_CONFIG_HOME || path.join(os.homedir(), ".config")
  return path.join(base, "opencode")
}

// An npm-style unpack may not keep the executable bit, and commands/run.md runs
// scripts/issues_run.sh directly.  A failure here never matters.
function makeExecutable() {
  const places = [
    ["scripts", [".sh", ".py"]],
    [path.join("scripts", "engines"), [".sh"]],
    ["hooks", [".sh", ".py"]],
  ]
  for (const [directory, extensions] of places) {
    let names = []
    try {
      names = fs.readdirSync(path.join(ROOT, directory))
    } catch {
      continue
    }
    for (const name of names) {
      if (!extensions.includes(path.extname(name))) continue
      const file = path.join(ROOT, directory, name)
      try {
        fs.chmodSync(file, fs.statSync(file).mode | 0o111)
      } catch {
        // ignored on purpose
      }
    }
  }
}

// [{name, description, body}] for the eight commands, rendered by Python.
function renderCommands() {
  const done = spawnSync("python3", [RENDER, "list", "--root", ROOT, "--plugin"], {
    encoding: "utf8",
    timeout: RENDER_TIMEOUT_MS,
  })
  if (done.error) throw done.error
  if (done.status !== 0) throw new Error(`${RENDER} failed: ${(done.stderr || "").trim()}`)
  return JSON.parse(done.stdout)
}

// The request refused: the instruction to send instead of the command.  Anything
// else (another exit status, a timeout, python3 missing) returns undefined and
// the command goes through, as a hook that cannot run never gets in the way.
function refusal(name, args, directory) {
  const env = { ...process.env }
  delete env.COPILOT_HOOK_DEPTH // the script would take this for Copilot's hook
  const payload = JSON.stringify({ prompt: `/issue-pilot:${name} ${args}`, cwd: directory })
  const hook = spawnSync("python3", [REQUIRE_REQUEST], {
    input: payload,
    encoding: "utf8",
    timeout: HOOK_TIMEOUT_MS,
    cwd: directory || undefined,
    env,
  })
  if (hook.error || hook.status !== 2 || !hook.stderr) return undefined
  const wrapped = spawnSync("python3", [REQUIRE_REQUEST, "opencode-refusal"], {
    input: hook.stderr,
    encoding: "utf8",
    timeout: HOOK_TIMEOUT_MS,
    env,
  })
  if (wrapped.error || wrapped.status !== 0 || !wrapped.stdout) return undefined
  return wrapped.stdout
}

// $ARGUMENTS replaced everywhere; a body with none gets the text after a blank
// line, as opencode does for a command file.
function withArguments(body, args) {
  if (body.includes("$ARGUMENTS")) return body.split("$ARGUMENTS").join(args)
  return args.trim() ? `${body}\n\n${args}` : body
}

async function register(ctx) {
  const plain = path.join(configDirectory(), "commands", "issue-pilot")
  if (fs.existsSync(plain)) {
    if (!warned) {
      warned = true
      say(
        `${plain} exists (installed by ./install.sh --opencode), so the plugin registers no command. ` +
          "To use the plugin instead, run ./install.sh --opencode --uninstall and start a new session.",
      )
    }
    return
  }
  makeExecutable()
  const commands = renderCommands()
  await ctx.command.transform((editor) => {
    for (const command of commands) {
      editor.add({
        name: `issue-pilot/${command.name}`,
        description: command.description,
        execute: async ({ sessionID, prompt, delivery }) => {
          const args = prompt && typeof prompt.text === "string" ? prompt.text : ""
          let text
          if (CHECKED.has(command.name)) text = refusal(command.name, args, ctx.location && ctx.location.directory)
          if (text === undefined) text = withArguments(command.body, args)
          await ctx.session.prompt({ ...prompt, sessionID, text, delivery })
        },
      })
    }
  })
}

export default {
  id: "issue-pilot",
  async setup(ctx) {
    try {
      await register(ctx)
    } catch (error) {
      // The plugin must never keep opencode from starting.
      say(`the plugin could not set itself up: ${error && error.message ? error.message : error}`)
    }
  },
}
