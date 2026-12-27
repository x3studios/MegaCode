import { EOL } from "node:os"
import path from "node:path"
import { Effect } from "effect"
import { Global } from "@opencode/util/global"
import { Commands } from "../../commands"
import { Runtime } from "../../../framework/runtime"
import { errorMessage } from "../../../util/error"
import { findAssets, homeDir, installAssets, mergeProviderConfig, PROVIDER_ID, tryReadConfig } from "./shared"

const handler = Effect.fn("cli.freegrid.install")(function* () {
  const global = yield* Global.Service
  const home = homeDir(global)
  const source = findAssets()
  if (!source) {
    return yield* Effect.fail(
      new Error("FreeGrid assets not found: set MEGACODE_FREEGRID_SOURCE to the folder holding freegrid.py"),
    )
  }
  const installed = installAssets(home, source)
  process.stdout.write(`FreeGrid assets -> ${home}${EOL}`)
  for (const item of installed) process.stdout.write(`  ${item}${EOL}`)

  const config = tryReadConfig(home)
  if (!config) {
    return yield* Effect.fail(new Error(`Invalid JSON in ${path.join(home, "freegrid.json")}`))
  }
  const result = mergeProviderConfig(global.config, config, home)
  if (result.status === "written") {
    process.stdout.write(
      `provider "${PROVIDER_ID}" registered in ${result.file} (models: ${result.models.join(", ")})${EOL}`,
    )
    return
  }
  if (result.status === "unparseable") {
    process.stderr.write(
      `Could not parse ${result.file} as plain JSON (comments?); left it untouched.${EOL}` +
        `Add the provider from ${result.snippetFile} to that file by hand.${EOL}`,
    )
    process.exitCode = 1
    return
  }
  return yield* Effect.fail(new Error(`Could not write ${result.file}: ${result.reason}`))
})

export default Runtime.handler(Commands.commands.freegrid.commands.install, () =>
  handler().pipe(
    Effect.catch((error) =>
      Effect.sync(() => {
        process.stderr.write(errorMessage(error) + EOL)
        process.exitCode = 1
      }),
    ),
  ),
)
