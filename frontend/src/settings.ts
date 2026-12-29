// The viewer's settings (vert goal, units, map and logbook filters, base layer), kept in localStorage: per browser, and optional.
import { reactive, watch } from 'vue'

export type Units = 'ft' | 'm'

const STORAGE_KEY = 'skintrackr.settings'
const METERS_PER_FOOT = 0.3048
const METERS_PER_MILE = 1609.344

/** Which period the map shows: every activity, the last 12 months, a calendar year ("2025"), or a custom range. */
export type MapPeriod = 'all' | 'last12' | 'custom' | `${number}`

export interface MapFilters {
  /** Activity types shown; empty shows every type. */
  sports: string[]
  period: MapPeriod
  /** The custom range's dates (YYYY-MM-DD); empty is open-ended. */
  from: string
  to: string
}

/** How the map's CalTopo export is set up. */
export interface CaltopoExport {
  /** Whole tracks that meet the area, or only their pieces inside it. */
  mode: 'whole' | 'clip'
  /** Whether the tracks go in a CalTopo folder, and its name. */
  folder: boolean
  folderName: string
}

export const DEFAULT_FOLDER_NAME = 'skintrackr exports'

/** Which entries the logbook lists, by what they're missing. */
export type LogbookStatus = 'all' | 'no-track' | 'no-strava' | 'off-map' | 'strava-only'

/** The logbook's own filters (apart from the map's). */
export interface LogbookFilters {
  /** One activity type; empty lists every type. */
  sport: string
  /** One calendar year ("2025"); empty lists every year. */
  year: string
  status: LogbookStatus
  /** Whether indoor and manual activities without a track are listed (they never have one). */
  showIndoor: boolean
}

const LOGBOOK_STATUSES: LogbookStatus[] = ['all', 'no-track', 'no-strava', 'off-map', 'strava-only']

interface Settings {
  /** Yearly vert goal, in meters (shown in `units`). */
  goalM: number
  units: Units
  mapFilters: MapFilters
  /** Whether the map shows satellite imagery rather than the topo map. */
  satellite: boolean
  /** How many activities were off the map (over its limit) when its warning was dismissed. */
  mapLimitDismissed: number
  caltopoExport: CaltopoExport
  logbookFilters: LogbookFilters
}

const DEFAULTS: Settings = {
  goalM: 500_000 * METERS_PER_FOOT,
  units: 'ft',
  mapFilters: { sports: [], period: 'all', from: '', to: '' },
  satellite: false,
  mapLimitDismissed: 0,
  caltopoExport: { mode: 'whole', folder: true, folderName: DEFAULT_FOLDER_NAME },
  logbookFilters: { sport: '', year: '', status: 'all', showIndoor: false },
}

const DATE = /^\d{4}-\d{2}-\d{2}$/

function loadMapFilters(saved: Partial<MapFilters> | undefined): MapFilters {
  const period = saved?.period
  const valid = period === 'all' || period === 'last12' || period === 'custom' || /^\d{4}$/.test(String(period))
  const date = (value: unknown) => (typeof value === 'string' && DATE.test(value) ? value : '')
  return {
    sports: Array.isArray(saved?.sports) ? saved.sports.filter((sport) => typeof sport === 'string') : [],
    period: valid ? (period as MapPeriod) : 'all',
    from: date(saved?.from),
    to: date(saved?.to),
  }
}

function loadCaltopoExport(saved: Partial<CaltopoExport> | undefined): CaltopoExport {
  return {
    mode: saved?.mode === 'clip' ? 'clip' : 'whole',
    folder: saved?.folder !== false,
    folderName: typeof saved?.folderName === 'string' ? saved.folderName : DEFAULT_FOLDER_NAME,
  }
}

function loadLogbookFilters(saved: Partial<LogbookFilters> | undefined): LogbookFilters {
  return {
    sport: typeof saved?.sport === 'string' ? saved.sport : '',
    year: typeof saved?.year === 'string' && /^\d{4}$/.test(saved.year) ? saved.year : '',
    status: LOGBOOK_STATUSES.includes(saved?.status as LogbookStatus) ? (saved?.status as LogbookStatus) : 'all',
    showIndoor: saved?.showIndoor === true,
  }
}

function load(): Settings {
  try {
    const saved: Partial<Settings> = JSON.parse(localStorage.getItem(STORAGE_KEY) ?? '{}')
    return {
      goalM: typeof saved.goalM === 'number' && saved.goalM > 0 ? saved.goalM : DEFAULTS.goalM,
      units: saved.units === 'm' ? 'm' : DEFAULTS.units,
      mapFilters: loadMapFilters(saved.mapFilters),
      satellite: saved.satellite === true,
      mapLimitDismissed:
        typeof saved.mapLimitDismissed === 'number' && saved.mapLimitDismissed > 0 ? saved.mapLimitDismissed : 0,
      caltopoExport: loadCaltopoExport(saved.caltopoExport),
      logbookFilters: loadLogbookFilters(saved.logbookFilters),
    }
  } catch {
    return {
      ...DEFAULTS,
      mapFilters: { ...DEFAULTS.mapFilters, sports: [] },
      caltopoExport: { ...DEFAULTS.caltopoExport },
      logbookFilters: { ...DEFAULTS.logbookFilters },
    }
  }
}

export const settings = reactive<Settings>(load())

watch(settings, (value) => {
  try {
    localStorage.setItem(STORAGE_KEY, JSON.stringify(value))
  } catch {
    // private mode or blocked storage: settings last for this visit only
  }
})

/** Meters in the chosen units. */
export function toUnits(meters: number): number {
  return settings.units === 'ft' ? meters / METERS_PER_FOOT : meters
}

/** A value in the chosen units, in meters. */
export function fromUnits(value: number): number {
  return settings.units === 'ft' ? value * METERS_PER_FOOT : value
}

/** Vert in the chosen units, e.g. "412,300 ft", or "412K ft" when compact. */
export function formatVert(meters: number, compact = false): string {
  const number = new Intl.NumberFormat(undefined, {
    notation: compact ? 'compact' : 'standard',
    maximumFractionDigits: compact ? 1 : 0,
  })
  return `${number.format(toUnits(meters))} ${settings.units}`
}

/** A distance in the chosen units' scale (km or mi), e.g. "12.4 mi". */
export function formatDistance(meters: number): string {
  const imperial = settings.units === 'ft'
  const value = meters / (imperial ? METERS_PER_MILE : 1000)
  return `${new Intl.NumberFormat(undefined, { maximumFractionDigits: 1 }).format(value)} ${imperial ? 'mi' : 'km'}`
}

/** A local start (`YYYY-MM-DDTHH:MM:SS`) as a date in the browser's locale, e.g. "Jan 10, 2025". */
export function formatDate(value: string): string {
  const [year, month, day] = value.slice(0, 10).split('-').map(Number)
  if (!year || !month || !day) return ''
  return new Date(year, month - 1, day).toLocaleDateString(undefined, {
    year: 'numeric',
    month: 'short',
    day: 'numeric',
  })
}

/** A local start (`YYYY-MM-DDTHH:MM:SS`) as a time of day in the browser's locale, e.g. "9:05 AM". */
export function formatTime(value: string): string {
  const [hour, minute] = value.slice(11, 16).split(':').map(Number)
  if (hour === undefined || minute === undefined || Number.isNaN(hour) || Number.isNaN(minute)) return ''
  return new Date(2000, 0, 1, hour, minute).toLocaleTimeString(undefined, { hour: 'numeric', minute: '2-digit' })
}

/** A duration in seconds, e.g. "2h 05m" or "45m". */
export function formatDuration(seconds: number): string {
  const minutes = Math.round(seconds / 60)
  const hours = Math.floor(minutes / 60)
  return hours ? `${hours}h ${String(minutes % 60).padStart(2, '0')}m` : `${minutes}m`
}
