<script setup lang="ts">
// One logbook entry in full: what skintrackr knows of the activity, what it's missing, and its links.
import { computed } from 'vue'
import { ArrowLeft, Download, ExternalLink, NotebookText } from '@lucide/vue'
import { gpxExportUrl, intervalsActivityUrl, MAP_TRACKS_LIMIT, stravaActivityUrl, type LogbookEntry } from '@/api'
import { formatDate, formatDistance, formatDuration, formatTime, formatVert } from '@/settings'
import { entryTitle } from '@/logbook'
import { sportColor, sportLabel } from '@/sports'
import PageCard from '@/components/PageCard.vue'

const props = defineProps<{ entry: LogbookEntry }>()
defineEmits<{ back: [] }>()

const subtitle = computed(() =>
  [formatDate(props.entry.start_date_local), formatTime(props.entry.start_date_local)].filter(Boolean).join(' · '),
)

const track = computed(() => {
  if (props.entry.origin === 'intervals-stub') return "None: intervals.icu can't share activities synced from Strava"
  if (props.entry.origin === 'strava-export') return 'None: only in your Strava export'
  if (!props.entry.has_track) return 'None: it was recorded without positions'
  if (!props.entry.on_map) return `Not on the map (older than your ${MAP_TRACKS_LIMIT.toLocaleString()} most recent)`
  return 'On the map'
})

// intervals.icu's sources, for people
const SOURCES: Record<string, string> = {
  GARMIN_CONNECT: 'Garmin Connect',
  MANUAL: 'Entered by hand',
  OAUTH_CLIENT: 'An app',
  UPLOAD: 'Uploaded file',
  STRAVA: 'Strava',
}
const source = computed(() => {
  if (props.entry.origin === 'strava-export') return 'Strava (from your export)'
  const value = props.entry.source
  return SOURCES[value] ?? (value ? value.charAt(0) + value.slice(1).toLowerCase().replaceAll('_', ' ') : 'Unknown')
})
</script>

<template>
  <PageCard :icon="NotebookText" :title="entryTitle(entry)" :subtitle="subtitle">
    <button class="back" type="button" @click="$emit('back')"><ArrowLeft class="icon-em" /> Logbook</button>

    <p v-if="entry.origin === 'intervals-stub' && !entry.name" class="hint">
      intervals.icu lists only its date for activities synced from Strava. Upload your Strava export again (in
      Settings) to see its name, sport and numbers.
    </p>

    <dl>
      <dt>Sport</dt>
      <dd><span class="dot" :style="{ background: sportColor(entry.type) }" />{{ entry.type ? sportLabel(entry.type) : 'Unknown' }}</dd>
      <dt>Distance</dt>
      <dd>{{ formatDistance(entry.distance) }}</dd>
      <dt>Elevation gain</dt>
      <dd>{{ formatVert(entry.total_elevation_gain) }}</dd>
      <dt>Moving time</dt>
      <dd>{{ entry.moving_time ? formatDuration(entry.moving_time) : '—' }}</dd>
      <dt>Track</dt>
      <dd :class="{ missing: !entry.has_track }">{{ track }}</dd>
      <dt>Strava</dt>
      <dd :class="{ missing: !entry.strava_id }">{{ entry.strava_id ? 'Linked' : 'Not linked' }}</dd>
      <dt>Recorded by</dt>
      <dd>{{ source }}</dd>
    </dl>

    <div class="links">
      <a v-if="entry.has_track" :href="gpxExportUrl(entry.key)" download>GPX<Download class="icon-em" /></a>
      <a v-if="entry.intervals_id" :href="intervalsActivityUrl(entry.intervals_id)" target="_blank" rel="noopener noreferrer">
        intervals.icu<ExternalLink class="icon-em" />
      </a>
      <a v-if="entry.strava_id" :href="stravaActivityUrl(entry.strava_id)" target="_blank" rel="noopener noreferrer">
        Strava<ExternalLink class="icon-em" />
      </a>
    </div>
  </PageCard>
</template>

<style scoped>
.back {
  position: absolute;
  top: 20px;
  left: 20px;
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 6px 10px;
  border: none;
  border-radius: 8px;
  background: none;
  color: #2d5a7b;
  font: inherit;
  font-size: 14px;
  font-weight: 600;
  cursor: pointer;
}

.back:hover {
  background: #f1f5f9;
}

.hint {
  max-width: 480px;
  margin: -12px auto 20px;
  color: #64748b;
  font-size: 14px;
  line-height: 1.5;
}

dl {
  display: grid;
  grid-template-columns: auto 1fr;
  gap: 10px 20px;
  max-width: 480px;
  margin: 0 auto 24px;
  font-size: 15px;
  text-align: left;
  color: #334155;
}

dt {
  color: #64748b;
}

dd {
  font-weight: 600;
}

dd.missing {
  color: #b45309;
}

.dot {
  display: inline-block;
  width: 10px;
  height: 10px;
  margin-right: 8px;
  border-radius: 50%;
  vertical-align: middle;
}

.links {
  display: flex;
  flex-wrap: wrap;
  justify-content: center;
  gap: 8px 20px;
}

.links a {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  color: #ea580c;
  font-weight: 600;
  text-decoration: none;
}

.links a:hover {
  text-decoration: underline;
}
</style>
