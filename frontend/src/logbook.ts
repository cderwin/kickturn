// The logbook's filters: which entries it lists, by sport, year, what they're missing and a text search.
import type { LogbookEntry } from '@/api'
import type { LogbookFilters, LogbookStatus } from '@/settings'
import { isIndoor, sportLabel } from '@/sports'

/** Each status filter's label. */
export const STATUS_LABELS: Record<LogbookStatus, string> = {
  all: 'All',
  'no-track': 'No track',
  'no-strava': 'No Strava link',
  'off-map': 'Not on the map',
  'strava-only': 'Strava only',
}

/** An entry's title: its name, else its sport (or that it's from Strava, when even its sport is unknown). */
export function entryTitle(entry: LogbookEntry): string {
  if (entry.name) return entry.name
  return entry.type || !isStravaOnly(entry) ? sportLabel(entry.type) : 'Strava activity'
}

/** Whether skintrackr has only Strava's record of an entry (no archive, so no track). */
export function isStravaOnly(entry: LogbookEntry): boolean {
  return entry.origin !== 'intervals'
}

/** An entry with its local start filled in from its UTC start, in the browser's timezone, where the server has none
 * (Strava-only entries: the export has only the UTC start). */
export function withLocalStart(entry: LogbookEntry): LogbookEntry {
  if (entry.start_date_local || !entry.start_date) return entry
  const start = new Date(entry.start_date)
  if (Number.isNaN(start.getTime())) return entry
  const pad = (n: number) => String(n).padStart(2, '0')
  const local = `${start.getFullYear()}-${pad(start.getMonth() + 1)}-${pad(start.getDate())}T${pad(start.getHours())}:${pad(start.getMinutes())}:${pad(start.getSeconds())}`
  return { ...entry, start_date_local: local }
}

/** Whether an entry is indoor or manual without a track: it never will have one, so it's hidden unless asked. */
export function isTrackless(entry: LogbookEntry): boolean {
  return !entry.has_track && (isIndoor(entry.type) || entry.source === 'MANUAL')
}

/** Whether an entry is missing what a status filter looks for. */
export function hasStatus(entry: LogbookEntry, status: LogbookStatus): boolean {
  switch (status) {
    case 'all':
      return true
    case 'no-track':
      return !entry.has_track
    case 'no-strava':
      return !entry.strava_id
    case 'off-map':
      return !entry.on_map
    case 'strava-only':
      return isStravaOnly(entry)
  }
}

/** Whether an entry passes the filters and its name or sport contains `search` (case ignored). */
export function matchesLogbook(entry: LogbookEntry, filters: LogbookFilters, search = ''): boolean {
  if (!filters.showIndoor && isTrackless(entry)) return false
  if (filters.sport && entry.type !== filters.sport) return false
  if (filters.year && !entry.start_date_local.startsWith(filters.year)) return false
  if (!hasStatus(entry, filters.status)) return false
  const query = search.trim().toLowerCase()
  return !query || entry.name.toLowerCase().includes(query) || sportLabel(entry.type).toLowerCase().includes(query)
}
