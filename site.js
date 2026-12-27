(() => {
  const header = document.querySelector(".site-header")
  const toggle = document.querySelector(".nav-toggle")
  const menu = document.getElementById("nav-menu")
  const reduceMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches

  const setMenu = (open) => {
    document.body.classList.toggle("nav-open", open)
    toggle?.setAttribute("aria-expanded", String(open))
  }

  toggle?.addEventListener("click", () => {
    setMenu(!document.body.classList.contains("nav-open"))
  })

  menu?.addEventListener("click", (event) => {
    if (event.target.closest("a")) setMenu(false)
  })

  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape") setMenu(false)
  })

  window.addEventListener("resize", () => {
    if (window.innerWidth > 860) setMenu(false)
  })

  const onScroll = () => {
    header?.classList.toggle("scrolled", window.scrollY > 12)
  }
  onScroll()
  window.addEventListener("scroll", onScroll, { passive: true })

  document.querySelectorAll("[data-year]").forEach((node) => {
    node.textContent = String(new Date().getFullYear())
  })

  const copyText = async (text) => {
    if (navigator.clipboard?.writeText) {
      await navigator.clipboard.writeText(text)
      return
    }
    const area = document.createElement("textarea")
    area.value = text
    area.setAttribute("readonly", "")
    area.style.position = "fixed"
    area.style.opacity = "0"
    document.body.appendChild(area)
    area.select()
    document.execCommand("copy")
    area.remove()
  }

  document.querySelectorAll(".copy").forEach((button) => {
    const initial = button.textContent
    let timer = 0

    button.addEventListener("click", async () => {
      const panel = button.closest(".code-panel")
      const code = panel?.querySelector("pre code, pre")
      if (!code) return

      try {
        await copyText(code.textContent.replace(/\n$/, ""))
        button.textContent = "Copied"
        button.classList.add("copied")
      } catch {
        button.textContent = "Select + Ctrl+C"
      }

      window.clearTimeout(timer)
      timer = window.setTimeout(() => {
        button.textContent = initial
        button.classList.remove("copied")
      }, 1800)
    })
  })

  const revealItems = Array.from(document.querySelectorAll(".reveal"))
  if (reduceMotion || !("IntersectionObserver" in window)) {
    revealItems.forEach((item) => item.classList.add("is-visible"))
  } else {
    revealItems.forEach((item, index) => {
      const siblings = item.parentElement ? Array.from(item.parentElement.children) : []
      const position = Math.max(0, siblings.indexOf(item))
      item.style.setProperty("--delay", `${Math.min(position % 4, 3) * 70}ms`)
      if (index < 0) item.classList.add("is-visible")
    })

    const observer = new IntersectionObserver(
      (entries) => {
        entries.forEach((entry) => {
          if (!entry.isIntersecting) return
          entry.target.classList.add("is-visible")
          observer.unobserve(entry.target)
        })
      },
      { threshold: 0.12, rootMargin: "0px 0px -8% 0px" },
    )

    revealItems.forEach((item) => observer.observe(item))
  }

  const navLinks = Array.from(document.querySelectorAll(".nav-links a"))
  const sections = navLinks
    .map((link) => document.querySelector(link.getAttribute("href")))
    .filter(Boolean)

  if ("IntersectionObserver" in window && sections.length) {
    const spy = new IntersectionObserver(
      (entries) => {
        entries.forEach((entry) => {
          if (!entry.isIntersecting) return
          navLinks.forEach((link) => {
            const active = link.getAttribute("href") === `#${entry.target.id}`
            link.classList.toggle("active", active)
            if (active) link.setAttribute("aria-current", "true")
            if (!active) link.removeAttribute("aria-current")
          })
        })
      },
      { rootMargin: "-40% 0px -55% 0px" },
    )

    sections.forEach((section) => spy.observe(section))
  }

  document.querySelectorAll(".faq details").forEach((detail) => {
    detail.addEventListener("toggle", () => {
      if (!detail.open) return
      document.querySelectorAll(".faq details").forEach((other) => {
        if (other !== detail) other.open = false
      })
    })
  })
})()
