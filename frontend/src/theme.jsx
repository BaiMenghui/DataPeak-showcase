import { createContext, useContext, useEffect, useId, useLayoutEffect, useRef, useState } from 'react'

const STORAGE_KEY = 'datapeak-theme'
const OPTIONS = { system: '跟随系统', light: '浅色', dark: '深色' }
const scheme = window.matchMedia('(prefers-color-scheme: dark)')
const ThemeContext = createContext({ theme: 'light' })

function normalize(value) {
  return Object.hasOwn(OPTIONS, value) ? value : 'system'
}

function loadPreference() {
  try {
    return normalize(window.localStorage.getItem(STORAGE_KEY))
  } catch {
    return 'system'
  }
}

export function ThemeProvider({ children }) {
  const [preference, setPreference] = useState(loadPreference)
  const [systemDark, setSystemDark] = useState(() => scheme.matches)
  const theme = preference === 'system' ? (systemDark ? 'dark' : 'light') : preference

  useLayoutEffect(() => {
    document.documentElement.dataset.theme = theme
  }, [theme])

  useEffect(() => {
    const updateSystem = () => setSystemDark(scheme.matches)
    const updateStorage = (event) => {
      if (event.key === STORAGE_KEY || event.key === null) setPreference(loadPreference())
    }
    scheme.addEventListener('change', updateSystem)
    window.addEventListener('storage', updateStorage)
    return () => {
      scheme.removeEventListener('change', updateSystem)
      window.removeEventListener('storage', updateStorage)
    }
  }, [])

  function choose(value) {
    setPreference(value)
    try {
      window.localStorage.setItem(STORAGE_KEY, value)
    } catch {
      // The current tab can still switch if browser storage is unavailable.
    }
  }

  return <ThemeContext.Provider value={{ theme, preference, choose }}>{children}</ThemeContext.Provider>
}

export function useTheme() {
  return useContext(ThemeContext).theme
}

export function ThemeSelect() {
  const { preference, choose } = useContext(ThemeContext)
  const [open, setOpen] = useState(false)
  const root = useRef(null)
  const trigger = useRef(null)
  const optionsId = useId()

  useEffect(() => {
    if (!open) return
    const dismiss = (event) => {
      if (!root.current?.contains(event.target)) setOpen(false)
    }
    document.addEventListener('pointerdown', dismiss)
    return () => document.removeEventListener('pointerdown', dismiss)
  }, [open])

  function close() {
    setOpen(false)
    trigger.current.focus()
  }

  return <div className="theme-menu" ref={root} onBlur={event => {
    if (!event.currentTarget.contains(event.relatedTarget)) setOpen(false)
  }} onKeyDown={event => {
    if (open && event.key === 'Escape') {
      event.stopPropagation()
      close()
    }
  }}>
    <button ref={trigger} type="button" className="theme-select"
      aria-label={`网页外观：${OPTIONS[preference]}`} aria-expanded={open} aria-controls={optionsId}
      onClick={() => setOpen(!open)}>{OPTIONS[preference]}</button>
    <div id={optionsId} className="theme-options" role="group" aria-label="网页外观选项" aria-hidden={!open}>
      {Object.entries(OPTIONS).map(([value, label]) => (
        <button key={value} type="button" aria-pressed={value === preference} tabIndex={open ? 0 : -1}
          onClick={() => { choose(value); close() }}>{label}</button>
      ))}
    </div>
  </div>
}
