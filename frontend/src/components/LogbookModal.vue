<script setup lang="ts">
// The logbook over the map: every activity skintrackr knows of, newest first, whether or not it has a track or is
// on the map (including those only Strava has, from intervals.icu's stubs or the athlete's Strava export), narrowed by its own filters (`settings.logbookFilters`) and a search. A row opens its entry
// (`LogbookEntryDetail`); the entry shown is the URL's (`?logbook=<key>`), so the back button returns to the list.
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { NotebookText } from '@lucide/vue'
import { api, type LogbookEntry } from '@/api'
import { entryTitle, isStravaOnly, matchesLogbook, STATUS_LABELS, withLocalStart } from '@/logbook'
import { formatDate, formatDistance, formatVert, settings, type LogbookStatus } from '@/settings'
import { sportColor, sportLabel } from '@/sports'
import LogbookEntryDetail from '@/components/LogbookEntryDetail.vue'
import ModalCard from '@/components/ModalCard.vue'
import PageCard from '@/components/PageCard.vue'

// rows rendered at first, and added each time the list is scrolled to its end
const PAGE = 100

const props = defineProps<{
  /** The entry shown, or null for the list. */
  selectedKey: string | null
}>()
const emit = defineEmits<{ close: []; select: [key: string]; back: []; uploaded: [key: string] }>()

const entries = ref<LogbookEntry[] | null>(null)
const error = ref('')
const search = ref('')
const filters = settings.logbookFilters
const shownCount = ref(PAGE)

async function load(): Promise<void> {
  try {
    entries.value = (await api.logbook()).entries.map(withLocalStart)
  } catch (e) {
    error.value = e instanceof Error ? e.message : String(e)
  }
}
onMounted(load)

const selected = computed(() => entries.value?.find((entry) => entry.key === props.selectedKey) ?? null)

const sports = computed(() => [...new Set((entries.value ?? []).map((e) => e.type))].sort((a, b) => sportLabel(a).localeCompare(sportLabel(b))))
const years = computed(() =>
  [...new Set((entries.value ?? []).map((e) => e.start_date_local.slice(0, 4)).filter((y) => /^\d{4}$/.test(y)))]
    .sort()
    .reverse(),
)
const filtered = computed(() => (entries.value ?? []).filter((entry) => matchesLogbook(entry, filters, search.value)))
const visible = computed(() => filtered.value.slice(0, shownCount.value))
const statuses = Object.entries(STATUS_LABELS) as [LogbookStatus, string][]

const subtitle = computed(() => {
  if (error.value) return ''
  if (!entries.value) return 'Loading your activities…'
  const total = entries.value.length
  const shown = filtered.value.length
  return shown === total ? `${total.toLocaleString()} activities` : `${shown.toLocaleString()} of ${total.toLocaleString()} activities`
})

watch([filtered], () => (shownCount.value = PAGE))

// more rows once the end of the list scrolls into view
const end = ref<HTMLElement | null>(null)
let observer: IntersectionObserver | null = null
watch(end, (element, previous) => {
  if (previous) observer?.unobserve(previous)
  if (!element) return
  observer ??= new IntersectionObserver((seen) => {
    if (seen.some((e) => e.isIntersecting)) shownCount.value += PAGE
  })
  observer.observe(element)
})
onBeforeUnmount(() => observer?.disconnect())

// a track uploaded for an entry: the logbook reloads, and the entry may have a new key (an activity only Strava had
// is now on intervals.icu)
async function onUploaded(key: string): Promise<void> {
  await load()
  emit('uploaded', key)
}

/** The entry's badges: what it's missing. */
function badges(entry: LogbookEntry): string[] {
  const shown: string[] = []
  if (isStravaOnly(entry)) shown.push('Strava only')
  if (!entry.has_track) shown.push('No track')
  else if (!entry.on_map) shown.push('Not on map')
  if (!entry.strava_id) shown.push('No Strava')
  return shown
}

function reset(): void {
  search.value = ''
  Object.assign(filters, { sport: '', year: '', status: 'all', showIndoor: false })
}
</script>

<template>
  <ModalCard label="logbook" :wide="!selected" @close="emit('close')">
    <LogbookEntryDetail v-if="selectedKey && selected" :entry="selected" @back="emit('back')" @uploaded="onUploaded" />
    <PageCard v-else :icon="NotebookText" title="Logbook" :subtitle="subtitle" wide>
      <p v-if="error" class="error">{{ error }}</p>
      <p v-else-if="selectedKey && entries" class="empty">
        That activity isn't in your logbook.
        <button class="link-button" type="button" @click="emit('back')">Show the logbook</button>
      </p>

      <template v-else-if="entries">
        <div class="filters">
          <input v-model="search" type="search" placeholder="Search names and sports" aria-label="Search" />
          <select v-model="filters.sport" aria-label="Sport">
            <option value="">All sports</option>
            <option v-for="sport in sports" :key="sport" :value="sport">{{ sportLabel(sport) }}</option>
          </select>
          <select v-model="filters.year" aria-label="Year">
            <option value="">All years</option>
            <option v-for="year in years" :key="year" :value="year">{{ year }}</option>
          </select>
        </div>
        <div class="filters">
          <div class="chips" role="group" aria-label="Missing">
            <button
              v-for="[status, label] in statuses"
              :key="status"
              type="button"
              class="chip"
              :aria-pressed="filters.status === status"
              @click="filters.status = status"
            >
              {{ label }}
            </button>
          </div>
          <label class="indoor"><input v-model="filters.showIndoor" type="checkbox" /> Indoor &amp; manual</label>
        </div>

        <ul v-if="visible.length" class="entries">
          <li v-for="entry in visible" :key="entry.key">
            <button type="button" @click="emit('select', entry.key)">
              <span class="dot" :style="{ background: sportColor(entry.type) }" />
              <span class="main">
                <strong>{{ entryTitle(entry) }}</strong>
                <small>{{ formatDate(entry.start_date_local) }}<template v-if="entry.type"> · {{ sportLabel(entry.type) }}</template></small>
              </span>
              <span class="badges">
                <span v-for="badge in badges(entry)" :key="badge" class="badge">{{ badge }}</span>
              </span>
              <span class="numbers">
                <span>{{ formatVert(entry.total_elevation_gain) }}</span>
                <small>{{ formatDistance(entry.distance) }}</small>
              </span>
            </button>
          </li>
          <li v-if="visible.length < filtered.length" ref="end" class="more">Loading more…</li>
        </ul>
        <p v-else class="empty">
          No activities match.
          <button class="link-button" type="button" @click="reset">Clear the filters</button>
        </p>
      </template>
    </PageCard>
  </ModalCard>
</template>

<style scoped>
.error {
  color: #b91c1c;
  font-size: 15px;
}

.empty {
  color: #475569;
  font-size: 15px;
  line-height: 1.6;
}

.link-button {
  margin-left: 4px;
  padding: 0;
  border: none;
  background: none;
  font: inherit;
  font-weight: 600;
  color: #2d5a7b;
  cursor: pointer;
}

.link-button:hover {
  text-decoration: underline;
}

.filters {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
  margin-bottom: 10px;
  font-size: 13px;
  text-align: left;
}

.filters input[type='search'] {
  flex: 1 1 200px;
}

.filters input[type='search'],
.filters select {
  padding: 7px 10px;
  border: 1px solid #cbd5e1;
  border-radius: 8px;
  background: white;
  color: #334155;
  font: inherit;
}

.chips {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  flex: 1 1 auto;
}

.chip {
  padding: 5px 10px;
  border: 1px solid #cbd5e1;
  border-radius: 999px;
  background: white;
  color: #334155;
  font: inherit;
  cursor: pointer;
}

.chip[aria-pressed='true'] {
  border-color: #ea580c;
  background: #fff7ed;
  color: #9a3412;
  font-weight: 600;
}

.indoor {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  color: #475569;
}

.entries {
  list-style: none;
  max-height: min(60vh, 640px);
  overflow-y: auto;
  margin-top: 6px;
  border-top: 1px solid #e2e8f0;
  text-align: left;
}

.entries li {
  border-bottom: 1px solid #e2e8f0;
}

.entries button {
  display: grid;
  grid-template-columns: auto 1fr auto auto;
  align-items: center;
  gap: 12px;
  width: 100%;
  padding: 10px 8px;
  border: none;
  background: none;
  color: #334155;
  font: inherit;
  font-size: 14px;
  text-align: left;
  cursor: pointer;
}

.entries button:hover {
  background: #f8fafc;
}

.dot {
  width: 10px;
  height: 10px;
  border-radius: 50%;
}

.main,
.numbers {
  display: flex;
  flex-direction: column;
  gap: 2px;
  min-width: 0;
}

.main strong {
  color: #0f172a;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

small {
  color: #64748b;
  font-size: 12px;
}

.numbers {
  align-items: flex-end;
  white-space: nowrap;
}

.badges {
  display: flex;
  flex-wrap: wrap;
  justify-content: flex-end;
  gap: 4px;
}

.badge {
  padding: 2px 8px;
  border-radius: 999px;
  background: #f1f5f9;
  color: #475569;
  font-size: 11px;
  font-weight: 600;
  white-space: nowrap;
}

.more {
  padding: 12px;
  color: #64748b;
  font-size: 13px;
  text-align: center;
}

@media (max-width: 520px) {
  .entries button {
    grid-template-columns: auto 1fr auto;
  }

  .badges {
    grid-column: 2 / -1;
    justify-content: flex-start;
  }
}
</style>
