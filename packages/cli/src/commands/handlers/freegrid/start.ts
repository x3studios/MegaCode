import { spawn } from "node:child_process"
import { EOL } from "node:os"
import path from "node:path"
import { Effect } from "effect"
import { Global } from "@opencode/util/global"
import { Commands } from "../../commands"
import { Runtime } from "../../../framework/runtime"
import { errorMessage } from "../../../util/error"
import {
  clearStartupLog,
  closeFd,
  ensureAssets,
  fetchHealth,
  gatewayUrl,
  logPath,
  openStartupLog,
  pythonBinary,
  readPid,
  sleep,
  startupLogPath,
  stateDir,
  tailLines,
  tryReadConfig,
} from "./shared"

const handler = Effect.fn("cli.freegrid.start")(function* () {
  const global = yield* Global.Service
  const { home, installed } = yield* ensureAssets(global)
  const config = tryReadConfig(home)
  if (!config) {
    return yield* Effect.fail(new Error(`Invalid JSON in ${path.join(home, "freegrid.json")}`))
  }

  const url = gatewayUrl(config)
  const running = yield* Effect.promise(() => fetchHealth(config))
  if (running?.ok) {
    process.stdout.write(`FreeGrid already running at ${running.base_url ?? `${url}/v1`}${EOL}`)
    return
  }

  const python = pythonBinary()
  if (!python) {
    return yield* Effect.fail(new Error("Python 3 not found on PATH (install python and 'pip install requests')"))
  }

  if (installed.length > 0) {
    process.stdout.write(`installed FreeGrid assets to ${home} (${installed.length} items)${EOL}`)
  }

  clearStartupLog(home)
  const errFd = openStartupLog(home, "w")
  // Bun.spawn children die with the CLI on Windows; node spawn detached survives the parent exit.
  const child = spawn(
    python,
    [path.join(home, "freegrid.py"), "--config", path.join(home, "freegrid.json"), "--state-dir", stateDir(home)],
    { cwd: home, detached: true, stdio: ["ignore", "ignore", errFd], windowsHide: true },
  )
  closeFd(errFd)
  child.unref()

  const deadline = Date.now() + 10_000
  const health = yield* Effect.promise(() => waitForHealth(config, deadline))
  if (!health?.ok) {
    const details = [tailLines(startupLogPath(home), 12), tailLines(logPath(home, config), 12)]
      .filter((block) => block.length > 0)
      .join(`${EOL}${EOL}`)
    return yield* Effect.fail(
      new Error(`FreeGrid did not answer at ${url}/health${details ? `${EOL}${details}` : ""}`),
    )
  }

  const profiles = health.auto_jb?.profiles?.length ?? 0
  process.stdout.write(
    [
      `FreeGrid ${health.version ?? ""} running at ${health.base_url ?? `${url}/v1`} (pid ${readPid(home) ?? "?"})`,
      `auto-jb: ${health.auto_jb?.enabled ? (health.auto_jb?.mode ?? "auto") : "off"}; ${profiles} profile(s) loaded`,
      `warp rotation: ${health.warp?.enabled ? "on" : "off"}; aliases: ${Object.keys(health.aliases ?? {}).join(", ")}`,
    ].join(EOL) + EOL,
  )
})

async function waitForHealth(config: Parameters<typeof fetchHealth>[0], deadline: number) {
  while (Date.now() < deadline) {
    await sleep(250)
    const health = await fetchHealth(config)
    if (health?.ok) return health
  }
  return undefined
}

export default Runtime.handler(Commands.commands.freegrid.commands.start, () =>
  handler().pipe(
    Effect.catch((error) =>
      Effect.sync(() => {
        process.stderr.write(errorMessage(error) + EOL)
        process.exitCode = 1
      }),
    ),
  ),
)
