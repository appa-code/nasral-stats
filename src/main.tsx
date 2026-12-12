import { memo, useEffect, useState } from "react"
import { createRoot } from "react-dom/client"
import {
  ActionIcon, Button, Drawer, Loader, MantineProvider, SegmentedControl,
  Tooltip, createTheme, useComputedColorScheme, useMantineColorScheme,
} from "@mantine/core"
import { useLocalStorage, useMediaQuery } from "@mantine/hooks"
import { Menu, Moon, PanelLeftClose, PanelLeftOpen, Sun } from "lucide-react"
import "@fontsource-variable/manrope"
import "@mantine/core/styles.css"
import "./style.css"
import { buildView, filterOptions, consequenceOptions, type Filter, modes, sections, titles, type Page, type Stats } from "./views"
import { EffectDetails, Method } from "./Overview"
import { Ranking } from "./Ranking"
import { Matrix } from "./Matrix"

const formatter = new Intl.DateTimeFormat("ru-RU", {
  day: "numeric", month: "short", hour: "2-digit", minute: "2-digit", timeZone: "Europe/Moscow",
})
const theme = createTheme({ cursorType: "pointer", primaryColor: "violet", fontFamily: '"Manrope Variable", sans-serif' })
const pages = Object.keys(sections) as Page[]

function useActiveSection(ready: boolean) {
  const [active, setActive] = useState<Page>("summary")
  useEffect(() => {
    if (!ready) return
    const targets = pages.map(key => document.getElementById(key)!)
    // The browser may have tried to follow the fragment before the data arrived.
    document.getElementById(location.hash.slice(1))?.scrollIntoView({ behavior: "instant" })

    function update() {
      const bottom = window.scrollY + window.innerHeight >= document.documentElement.scrollHeight - 2
      const threshold = Math.max(105, window.innerHeight * 0.25)
      let index = 0
      while (index + 1 < targets.length && targets[index + 1].getBoundingClientRect().top <= threshold) index++
      setActive(bottom ? pages[pages.length - 1] : pages[index])
    }
    const observer = new ResizeObserver(update)
    targets.forEach(el => observer.observe(el))
    window.addEventListener("scroll", update, { passive: true })
    window.addEventListener("resize", update)
    update()
    return () => {
      observer.disconnect()
      window.removeEventListener("scroll", update)
      window.removeEventListener("resize", update)
    }
  }, [ready])
  return active
}

function Navigation({ page, compact, close }: { page: Page; compact: boolean; close?: () => void }) {
  return <nav aria-label="Разделы статистики">
    {pages.map(key => {
      const { name, icon: Icon } = sections[key]
      return <Tooltip key={key} label={name} position="right" disabled={!compact}>
        <a href={"#" + key} onClick={close} aria-label={name} aria-current={page === key ? "location" : undefined}>
          <Icon aria-hidden size={19} strokeWidth={1.9}/>
          {!compact && name}
        </a>
      </Tooltip>
    })}
  </nav>
}

const Dashboard = memo(function Dashboard({ page, stats }: { page: Page; stats: Stats }) {
  const [mode, setMode] = useState(0)
  const [filter, setFilter] = useState<Filter>("all")
  const [query, setQuery] = useState("")
  const [selectedId, setSelectedId] = useState<number>()
  const selected = stats.players.find(p => p.id === selectedId)
  const options: string[] = modes[page]
  const view = page === "matrix" ? null : buildView(page, mode, stats, filter)
  const hasFilter = page === "summary" || page === "luck" || page === "impact"
  const inspectEffects = page === "summary" || page === "impact" || page === "judge"
  return <section id={page} className="dashboard" aria-labelledby={page + "-title"}>
    <div className="intro">
      <h2 id={page + "-title"}>{titles[page]}</h2>
      <p className="note">{view?.note ?? "В строках указаны отправители, в столбцах — получатели. Нажмите на ячейку, чтобы увидеть эффекты и блокировки."}</p>
      <Method page={page} stats={stats} filter={filter}/>
    </div>
    <div className="panel">
      {(options.length > 0 || hasFilter) && <div className="modes">
        {options.length > 0 && <SegmentedControl aria-label={"Режим · " + titles[page]} radius="md" size="sm" value={options[mode]}
          data={options} onChange={value => setMode(options.indexOf(value))}/>}
        {hasFilter && <SegmentedControl aria-label={"Тип эффекта · " + titles[page]} radius="md" size="sm"
          value={filter} data={page === "impact" ? consequenceOptions : filterOptions} onChange={value => setFilter(value as Filter)}/>}
      </div>}
      {view ? <Ranking key={mode + filter} players={stats.players} view={view} title={titles[page]}
        showSources={page === "summary"} showShares={page === "summary" && filter === "all"} onPlayer={inspectEffects ? p => setSelectedId(p.id) : undefined}
        query={query} onQueryChange={setQuery}/> : <Matrix key={mode} stats={stats} mode={mode}/>}
    </div>
    {selected && inspectEffects && <EffectDetails player={selected} page={page} mode={mode}
      impact={filter} close={() => setSelectedId(undefined)}/>}
  </section>
})

function App() {
  const [collapsed, setCollapsed] = useLocalStorage({ key: "nasral-sidebar-collapsed", defaultValue: false })
  const mobile = useMediaQuery("(max-width: 800px)", false, { getInitialValueInEffect: false })
  const [opened, setOpened] = useState(false)
  const { toggleColorScheme } = useMantineColorScheme()
  const dark = useComputedColorScheme("light", { getInitialValueInEffect: false }) === "dark"
  const label = dark ? "Светлая тема" : "Тёмная тема"
  const toggleLabel = mobile ? "Открыть меню" : collapsed ? "Развернуть меню" : "Свернуть меню"
  const Toggle = mobile ? Menu : collapsed ? PanelLeftOpen : PanelLeftClose
  const [stats, setStats] = useState<Stats>()
  const page = useActiveSection(!!stats)
  const [error, setError] = useState(false)
  useEffect(() => {
    const controller = new AbortController()
    async function refresh() {
      try {
        const response = await fetch("./stats.json", {cache: "no-cache", signal: controller.signal})
        if (!response.ok) throw Error()
        const data = await response.json()
        if (!data.players?.[0]?.effects || !data.players[0].removals || !Array.isArray(data.attacks) || !Number.isFinite(Date.parse(data.updatedAt))) throw Error()
        setStats(data)
        setError(false)
      } catch {
        if (!controller.signal.aborted) setError(true)
      }
    }
    refresh()
    const timer = setInterval(refresh, 5 * 60 * 1000)
    return () => { controller.abort(); clearInterval(timer) }
  }, [])

  return <div className={"layout" + (collapsed ? " compact" : "")}>
    <header>
      <ActionIcon size={38} radius="md" variant="subtle" color="gray" aria-label={toggleLabel}
        title={toggleLabel} aria-expanded={mobile ? opened : !collapsed}
        onClick={() => mobile ? setOpened(true) : setCollapsed(!collapsed)}>
        <Toggle size={21}/>
      </ActionIcon>
      <div className="logo">NASRAL <span>2026</span></div>
      {stats && <time dateTime={stats.updatedAt}><span>Обновлено </span>{formatter.format(new Date(stats.updatedAt))} МСК</time>}
      <ActionIcon size={38} radius="md" variant="subtle" color="gray" className="theme"
        onClick={() => toggleColorScheme()} aria-label={label} title={label}>
        {dark ? <Sun size={21}/> : <Moon size={21}/>}
      </ActionIcon>
    </header>
    {mobile ? <Drawer opened={opened} onClose={() => setOpened(false)} size="min(285px, 85vw)"
      title={<b>NASRAL 2026</b>} closeButtonProps={{"aria-label": "Закрыть меню"}}>
      <Navigation page={page} compact={false} close={() => setOpened(false)}/>
    </Drawer> : <aside><Navigation page={page} compact={collapsed}/></aside>}
    <main>
      <h1 className="sr-only">Статистика NASRAL 2026</h1>
      {error && <div className="notice panel" role="alert">Не удалось обновить данные
        <Button variant="light" onClick={() => window.location.reload()}>Повторить</Button></div>}
      {stats ? pages.map(key => <Dashboard key={key} stats={stats} page={key}/>) :
        !error && <div className="panel notice"><Loader aria-label="Загрузка"/></div>}
    </main>
  </div>
}

createRoot(document.getElementById("root")!).render(
  <MantineProvider defaultColorScheme="auto" theme={theme}><App/></MantineProvider>
)
