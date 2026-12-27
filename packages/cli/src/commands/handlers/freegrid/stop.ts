import { EOL } from "node:os"
import { Effect } from "effect"
import { Global } from "@opencode/util/global"
import { Commands } from "../../commands"
import { Runtime } from "../../../framework/runtime"
import { errorMessage } from "../../../util/error"
import {
  fetchHealth,
  gatewayUrl,
  homeDir,
  isProcessAlive,
  pidFile,
  readPid,
  removePidFile,
  sleep,
  tryReadConfig,
} from "./shared"

const handler = Effect.fn("cli.freegrid.stop")(function* () {
  const global = yield* Global.Service
  const home = homeDir(global)
  const config = tryReadConfig(home) ?? {}
  const health = yield* Effect.promise(() => fetchHealth(config))
  const pid = readPid(home)
  if (pid === undefined && !health?.ok) {
    process.stdout.write(`FreeGrid is not running${EOL}`)
    return
  }
  const url = gatewayUrl(config)
  if (pid === undefined) {
    return yield* Effect.fail(
      new Error(`FreeGrid answers at ${url}/v1 but ${pidFile(home)} is missing; stop the python process by hand`),
    )
  }

  if (isProcessAlive(pid)) process.kill(pid)
  for (let attempt = 0; attempt < 60; attempt++) {
    const health = yield* Effect.promise(() => fetchHealth(config))
    if (!health?.ok && !isProcessAlive(pid)) break
    yield* Effect.promise(() => sleep(100))
  }
  if (isProcessAlive(pid)) {
    return yield* Effect.fail(new Error(`Process ${pid} did not exit after 6s; kill it with: taskkill /PID ${pid} /F`))
  }
  removePidFile(home)
  process.stdout.write(`FreeGrid stopped (pid ${pid})${EOL}`)
})

export default Runtime.handler(Commands.commands.freegrid.commands.stop, () =>
  handler().pipe(
    Effect.catch((error) =>
      Effect.sync(() => {
        process.stderr.write(errorMessage(error) + EOL)
        process.exitCode = 1
      }),
    ),
  ),
)
