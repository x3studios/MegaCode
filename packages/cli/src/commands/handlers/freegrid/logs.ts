import { EOL } from "node:os"
import { existsSync } from "node:fs"
import { Effect } from "effect"
import { Global } from "@opencode/util/global"
import { Commands } from "../../commands"
import { Runtime } from "../../../framework/runtime"
import { errorMessage } from "../../../util/error"
import { homeDir, logPath, tailLines, tryReadConfig } from "./shared"

const handler = Effect.fn("cli.freegrid.logs")(function* (
  input: Runtime.Input<typeof Commands.commands.freegrid.commands.logs>,
) {
  const global = yield* Global.Service
  const home = homeDir(global)
  const file = logPath(home, tryReadConfig(home) ?? {})
  if (!existsSync(file)) {
    process.stderr.write(`no log file at ${file}${EOL}`)
    process.exitCode = 1
    return
  }
  const lines = tailLines(file, input.lines)
  process.stdout.write((lines || "(log is empty)") + EOL)
})

export default Runtime.handler(Commands.commands.freegrid.commands.logs, (input) =>
  handler(input).pipe(
    Effect.catch((error) =>
      Effect.sync(() => {
        process.stderr.write(errorMessage(error) + EOL)
        process.exitCode = 1
      }),
    ),
  ),
)
