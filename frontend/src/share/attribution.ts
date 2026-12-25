import { channels, type ShareKind } from './links.ts'

type ShareEvent = 'share_intent' | 'copy_ok' | 'native_handoff' | 'poster_ready' | 'pack_ready' | 'share_clicks'
// Match the aggregate endpoint's funnel vocabulary. Keep the finer client
// action in content, never an arbitrary UTM string or a resource identifier.
const events = {
  share_intent: 'share_open', copy_ok: 'copy_link', native_handoff: 'native_share',
  poster_ready: 'poster_export', pack_ready: 'export', share_clicks: 'landing',
} as const
function context() {
  try {
    const attr = JSON.parse(sessionStorage.getItem('sakura:attr') || '{}')
    const value = attr.utm_source || attr.from
    const medium = attr.utm_medium || attr.entry
    return {
      source: channels.utm_source.includes(value) ? value : value ? 'other' : 'direct',
      medium: channels.utm_medium.includes(medium) ? medium : 'direct',
      campaign: channels.utm_campaign.includes(attr.utm_campaign) ? attr.utm_campaign : '',
    }
  } catch { return { source: 'direct', medium: 'direct', campaign: '' } }
}

export function trackShare(event: ShareEvent, kind: ShareKind) {
  try {
    if (!Object.hasOwn(events, event) || !['photo', 'collection', 'creator', 'challenge'].includes(kind)) return
    void fetch('/api/v1/stats/share', {
      method: 'POST', keepalive: true, credentials: 'omit', referrerPolicy: 'no-referrer',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ events: [{ event: events[event], content: event, target_kind: kind, ...context() }] }),
    }).catch(() => {})
  } catch { /* Best effort only. */ }
}

// Only a matching same-origin short-link navigation counts as an arrival.
// Retained session attribution alone would double-count ordinary SPA navigation.
let arrivalTracked = false
export function trackShareArrival(kind: ShareKind, key: string) {
  if (arrivalTracked || !document.referrer) return
  try {
    const ref = new URL(document.referrer)
    if (ref.origin === location.origin && ref.pathname === `/s/${kind}/${encodeURIComponent(key)}`) {
      arrivalTracked = true
      trackShare('share_clicks', kind)
    }
  } catch { /* No referrer data is sent. */ }
}
