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
// Besides the commands the plugin registers three hooks, for the sessions of an
// autonomous run (see "The hooks" below): it denies the `question` tool there, so
// a run never hangs on a question nobody will answer, and it asks the usage guard
// (hooks/usage-guard.sh, one script for every host) before tool calls of sessions
// served by the `claude-agent` provider.
//
// The toolkit is the directory this file is in the package of: opencode unpacks
// the whole repository (`opencode plugin add git+https://github.com/INGEOTEC/issue-pilot`),
// so scripts/, hooks/ and commands/ are one level above this file.
import { spawn, spawnSync } from "node:child_process"
import fs from "node:fs"
import os from "node:os"
import path from "node:path"
import { fileURLToPath } from "node:url"

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..")
const REQUIRE_REQUEST = path.join(ROOT, "hooks", "require_request.py")
const RENDER = path.join(ROOT, "scripts", "opencode_commands.py")
const PILOT_CONFIG = path.join(ROOT, "scripts", "pilot_config.py")
const USAGE_GUARD = path.join(ROOT, "hooks", "usage-guard.sh")

// The commands whose request is checked before the model sees them.
const CHECKED = new Set(["plan", "fix"])
const HOOK_TIMEOUT_MS = 10000
const RENDER_TIMEOUT_MS = 30000

// The provider whose usage the guard can read: every model call of a `claude-agent`
// model is made by the local Claude Code, on the Claude plan the guard measures.
const GUARDED_PROVIDER = "claude-agent"

// After the guard let a call through, the next 60 seconds of tool calls are let
// through without asking it again.  The guard throttles its own measurements, but
// a bash process per tool call would still be waste, and this runs in a server
// that every session shares.  Only an answer of 0 is remembered: a refusal never
// is, and it forgets the answers before it.
const GUARD_CACHE_MS = 60 * 1000

// The sessions whose provider the plugin has seen, so the map cannot grow forever.
const MAX_SESSIONS_KEPT = 2000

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

// ------------------------------------------------------------------ the hooks
// The directory the driver keeps its files under, asked of the Python that
// decides it (ISSUE_PILOT_HOME, else CLAUDE_CONFIG_DIR, else ~/.claude), once.
// null when it cannot be told: then no session is taken for a run's.
function pilotHome() {
  const done = spawnSync("python3", [PILOT_CONFIG, "home"], { encoding: "utf8", timeout: HOOK_TIMEOUT_MS })
  if (done.error || done.status !== 0) return null
  return done.stdout.trim() || null
}

// The marker the opencode engine of the driver writes before each non-interactive
// session: $home/opencode-sessions/<session id>, holding the provider of the run's
// model.  The server does not share the driver's environment, so this file is how a
// session is known to belong to a run.  {provider} is null for no marker.
function readMarker(home, sessionID) {
  if (!home || typeof sessionID !== "string" || !/^[A-Za-z0-9_-]+$/.test(sessionID)) return null
  try {
    return { provider: fs.readFileSync(path.join(home, "opencode-sessions", sessionID), "utf8").trim() }
  } catch {
    return null
  }
}

const QUESTION_DENIED =
  "issue-pilot: this is an unattended run (nobody is watching and nobody will answer), so the " +
  "`question` tool is not available. Do not ask again: decide with a sensible default and record " +
  "the decision in the issue comment."

// What the guard is run with: the signal that makes it read the Claude windows for
// an opencode session, and ISSUE_PILOT_RUN for a session of a run (a halt on record
// then stops it at the very next call).  Nothing of Copilot's reaches it.
function guardEnvironment(inRun) {
  const env = { ...process.env, ISSUE_PILOT_ENGINE: "opencode", ISSUE_PILOT_OPENCODE_PROVIDER: GUARDED_PROVIDER }
  delete env.COPILOT_HOOK_DEPTH
  if (inRun) env.ISSUE_PILOT_RUN = "1"
  else delete env.ISSUE_PILOT_RUN
  return env
}

// Runs the guard in hook mode, asynchronously: it may sleep for hours inside, and
// the server must keep serving every other session meanwhile.  Resolves to
// {code, stderr}, or null when it could not be run at all.
function runGuard(inRun) {
  return new Promise((resolve) => {
    let stderr = ""
    let child
    try {
      child = spawn("bash", [USAGE_GUARD], { env: guardEnvironment(inRun), stdio: ["ignore", "ignore", "pipe"] })
    } catch {
      resolve(null)
      return
    }
    child.stderr.on("data", (chunk) => {
      stderr += chunk
    })
    child.on("error", () => resolve(null))
    child.on("close", (code) => resolve({ code, stderr }))
  })
}

// Registers the hooks and returns the function that disposes them.
async function registerHooks(ctx, registrations) {
  const home = pilotHome()
  // The provider of each session, as the `context` hook saw it: that hook runs
  // before every model call, hence before every tool call of the session.
  const providers = new Map()
  // The last time the guard answered 0, and the ask in flight, per kind of
  // session (a run's and a person's differ in what the guard does with a halt).
  const lastOk = { run: 0, person: 0 }
  const inflight = { run: null, person: null }

  const deny = (event, message) => {
    event.effect = "deny"
    event.message = message
  }

  // The guard's answer for a kind of session: a refusal's message, or undefined.
  // Concurrent asks share one run of the guard, so a session that is waiting out a
  // window is not overtaken by its own parallel tool calls.
  const askGuard = (inRun) => {
    const kind = inRun ? "run" : "person"
    if (Date.now() - lastOk[kind] < GUARD_CACHE_MS) return Promise.resolve(undefined)
    if (!inflight[kind]) {
      inflight[kind] = runGuard(inRun)
        .then((answer) => {
          if (answer && answer.code === 2) {
            lastOk.run = 0
            lastOk.person = 0
            return answer.stderr.trim() || "issue-pilot usage guard: the call is refused."
          }
          // Any other end -- exit 0, another code, no bash -- lets the call through.
          if (answer && answer.code === 0) lastOk[kind] = Date.now()
          return undefined
        })
        .finally(() => {
          inflight[kind] = null
        })
    }
    return inflight[kind]
  }

  const hooks = [
    [
      "session",
      "context",
      async (event) => {
        const provider = event && event.model && event.model.providerID
        if (!event || typeof event.sessionID !== "string" || typeof provider !== "string") return
        providers.delete(event.sessionID)
        providers.set(event.sessionID, provider)
        if (providers.size > MAX_SESSIONS_KEPT) providers.delete(providers.keys().next().value)
      },
    ],
    [
      "permission",
      "evaluate",
      async (event) => {
        try {
          const marker = readMarker(home, event.sessionID)
          if (event.action === "question") {
            if (marker) deny(event, QUESTION_DENIED)
            return
          }
          // Served by Claude: the model the `context` hook saw; for a session of a
          // run it has not seen (it should always have), the provider its marker
          // says.  Any other session is none of the guard's business.
          const provider = providers.has(event.sessionID) ? providers.get(event.sessionID) : marker && marker.provider
          if (provider !== GUARDED_PROVIDER) return
          const refusal = await askGuard(Boolean(marker))
          if (refusal) deny(event, refusal)
        } catch {
          // A hook that fails lets the call through: it must never break a session.
        }
      },
    ],
  ]
  for (const [domain, name, callback] of hooks) {
    try {
      const registration = await ctx[domain].hook(name, callback)
      registrations.push(registration)
    } catch (error) {
      say(`could not register the ${domain} ${name} hook: ${error && error.message ? error.message : error}`)
    }
  }
}

function disposeAll(registrations) {
  for (const registration of registrations.splice(0)) {
    try {
      if (registration && typeof registration.dispose === "function") registration.dispose()
    } catch {
      // ignored on purpose
    }
  }
}

async function register(ctx, registrations) {
  await registerHooks(ctx, registrations)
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
  // Returns the function that disposes the hooks (and nothing else needs disposing).
  async setup(ctx) {
    const registrations = []
    try {
      await register(ctx, registrations)
    } catch (error) {
      // The plugin must never keep opencode from starting.
      say(`the plugin could not set itself up: ${error && error.message ? error.message : error}`)
    }
    return () => disposeAll(registrations)
  },
}
