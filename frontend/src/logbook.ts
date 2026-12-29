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
