import { type ComponentProps } from "solid-js"

// Mega Code mark: a single big block M with a shadow copy.
const M_PATH = "M4 4h14l14 20L46 4h14v56H46V26L32 44 18 26v34H4z"

// "MEGA CODE" pixel wordmark, 5x7 glyphs on a 6px grid (43 columns, 42px tall).
const WORD_PATH =
  "M0 0h6v6h-6zM24 0h6v6h-6zM0 6h6v6h-6zM6 6h6v6h-6zM18 6h6v6h-6zM24 6h6v6h-6zM0 12h6v6h-6zM12 12h6v6h-6zM24 12h6v6h-6zM0 18h6v6h-6zM12 18h6v6h-6zM24 18h6v6h-6zM0 24h6v6h-6zM24 24h6v6h-6zM0 30h6v6h-6zM24 30h6v6h-6zM0 36h6v6h-6zM24 36h6v6h-6zM36 0h6v6h-6zM42 0h6v6h-6zM48 0h6v6h-6zM54 0h6v6h-6zM60 0h6v6h-6zM36 6h6v6h-6zM36 12h6v6h-6zM36 18h6v6h-6zM42 18h6v6h-6zM48 18h6v6h-6zM54 18h6v6h-6zM60 18h6v6h-6zM36 24h6v6h-6zM36 30h6v6h-6zM36 36h6v6h-6zM42 36h6v6h-6zM48 36h6v6h-6zM54 36h6v6h-6zM60 36h6v6h-6zM78 0h6v6h-6zM84 0h6v6h-6zM90 0h6v6h-6zM96 0h6v6h-6zM72 6h6v6h-6zM72 12h6v6h-6zM72 18h6v6h-6zM84 18h6v6h-6zM90 18h6v6h-6zM96 18h6v6h-6zM72 24h6v6h-6zM96 24h6v6h-6zM72 30h6v6h-6zM96 30h6v6h-6zM78 36h6v6h-6zM84 36h6v6h-6zM90 36h6v6h-6zM96 36h6v6h-6zM114 0h6v6h-6zM120 0h6v6h-6zM126 0h6v6h-6zM108 6h6v6h-6zM132 6h6v6h-6zM108 12h6v6h-6zM132 12h6v6h-6zM108 18h6v6h-6zM114 18h6v6h-6zM120 18h6v6h-6zM126 18h6v6h-6zM132 18h6v6h-6zM108 24h6v6h-6zM132 24h6v6h-6zM108 30h6v6h-6zM132 30h6v6h-6zM108 36h6v6h-6zM132 36h6v6h-6zM174 0h6v6h-6zM180 0h6v6h-6zM186 0h6v6h-6zM192 0h6v6h-6zM168 6h6v6h-6zM168 12h6v6h-6zM168 18h6v6h-6zM168 24h6v6h-6zM168 30h6v6h-6zM174 36h6v6h-6zM180 36h6v6h-6zM186 36h6v6h-6zM192 36h6v6h-6zM210 0h6v6h-6zM216 0h6v6h-6zM222 0h6v6h-6zM204 6h6v6h-6zM228 6h6v6h-6zM204 12h6v6h-6zM228 12h6v6h-6zM204 18h6v6h-6zM228 18h6v6h-6zM204 24h6v6h-6zM228 24h6v6h-6zM204 30h6v6h-6zM228 30h6v6h-6zM210 36h6v6h-6zM216 36h6v6h-6zM222 36h6v6h-6zM240 0h6v6h-6zM246 0h6v6h-6zM252 0h6v6h-6zM258 0h6v6h-6zM240 6h6v6h-6zM264 6h6v6h-6zM240 12h6v6h-6zM264 12h6v6h-6zM240 18h6v6h-6zM264 18h6v6h-6zM240 24h6v6h-6zM264 24h6v6h-6zM240 30h6v6h-6zM264 30h6v6h-6zM240 36h6v6h-6zM246 36h6v6h-6zM252 36h6v6h-6zM258 36h6v6h-6zM276 0h6v6h-6zM282 0h6v6h-6zM288 0h6v6h-6zM294 0h6v6h-6zM300 0h6v6h-6zM276 6h6v6h-6zM276 12h6v6h-6zM276 18h6v6h-6zM282 18h6v6h-6zM288 18h6v6h-6zM294 18h6v6h-6zM300 18h6v6h-6zM276 24h6v6h-6zM276 30h6v6h-6zM276 36h6v6h-6zM282 36h6v6h-6zM288 36h6v6h-6zM294 36h6v6h-6zM300 36h6v6h-6z"

// "MEGA" occupies the first 23 columns (0..137); "CODE" starts at column 28 (x=168).
const MEGA_PATH = WORD_PATH.split(/(?=M)/)
  .filter((segment) => {
    const x = Number(segment.slice(1).split(" ")[0])

    return x < 150
  })
  .join("")

const CODE_PATH = WORD_PATH.split(/(?=M)/)
  .filter((segment) => {
    const x = Number(segment.slice(1).split(" ")[0])

    return x >= 150
  })
  .join("")

export const Mark = (props: { class?: string }) => {
  return (
    <svg
      data-component="logo-mark"
      classList={{ [props.class ?? ""]: !!props.class }}
      viewBox="0 0 68 68"
      fill="none"
      xmlns="http://www.w3.org/2000/svg"
    >
      <path data-slot="logo-logo-mark-shadow" d={M_PATH} transform="translate(4 4)" fill="var(--icon-weak-base)" />
      <path data-slot="logo-logo-mark-m" d={M_PATH} fill="var(--icon-strong-base)" />
    </svg>
  )
}

export const Splash = (props: Pick<ComponentProps<"svg">, "ref" | "class">) => {
  return (
    <svg
      ref={props.ref}
      data-component="logo-splash"
      classList={{ [props.class ?? ""]: !!props.class }}
      viewBox="0 0 80 100"
      fill="none"
      xmlns="http://www.w3.org/2000/svg"
    >
      <path
        d="M8 92V8h20l12 18 12-18h20v84H56V36L40 58 24 36v56z"
        transform="translate(4 2)"
        fill="var(--icon-weak-base)"
      />
      <path d="M8 92V8h20l12 18 12-18h20v84H56V36L40 58 24 36v56z" fill="var(--icon-strong-base)" />
    </svg>
  )
}

export const Logo = (props: { class?: string }) => {
  return (
    <svg
      xmlns="http://www.w3.org/2000/svg"
      viewBox="0 0 306 42"
      fill="none"
      classList={{ [props.class ?? ""]: !!props.class }}
    >
      <g>
        <path d={MEGA_PATH} fill="var(--icon-base)" />
        <path d={CODE_PATH} fill="var(--icon-strong-base)" />
      </g>
    </svg>
  )
}
