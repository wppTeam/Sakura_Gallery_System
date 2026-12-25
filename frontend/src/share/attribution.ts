import { channels, type ShareKind } from './links.ts'

type ShareEvent = 'share_intent' | 'copy_ok' | 'native_handoff' | 'poster_ready' | 'pack_ready' | 'share_clicks' | 'challenge_submit'
// Match the aggregate endpoint's funnel vocabulary. Keep the finer client
// action in content, never an arbitrary UTM string or a resource identifier.
const events = {
  share_intent: 'share_open', copy_ok: 'copy_link', native_handoff: 'native_share',
  poster_ready: 'poster_export', pack_ready: 'export', share_clicks: 'landing', challenge_submit: 'challenge_submit',
} as const
const staticPages = { '/': 'home', '/spectrum': 'spectrum', '/open-api': 'open-api', '/challenges': 'challenges' } as const
const sections = { photo: 'photo', collections: 'collection', u: 'creator', challenges: 'challenge' } as const
type Target = ShareKind | typeof staticPages[keyof typeof staticPages]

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

export function trackShare(event: ShareEvent, kind: Target) {
  try {
    if (!Object.hasOwn(events, event) || ![...Object.values(sections), ...Object.values(staticPages)].includes(kind)) return
    void fetch('/api/v1/stats/share', {
      method: 'POST', keepalive: true, credentials: 'omit', referrerPolicy: 'no-referrer',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ events: [{ event: events[event], content: event === 'challenge_submit' ? 'challenge' : event, target_kind: kind, ...context() }] }),
    }).catch(() => {})
  } catch { /* Best effort only. */ }
}

// Consume only at initial navigation, after the router has saved and removed UTM fields.
export function trackShareArrival(path: string) {
  const match = /^\/(photo|collections|u|challenges)\/([a-zA-Z0-9_-]+)$/.exec(path)
  const kind = match ? sections[match[1] as keyof typeof sections] : staticPages[path as keyof typeof staticPages]
  let arrived = false
  try {
    const raw = sessionStorage.getItem('sakura:arrival')
    sessionStorage.removeItem('sakura:arrival')
    const marker = JSON.parse(raw || 'null')
    const age = Date.now() - marker?.at
    arrived = marker?.path === path && age >= 0 && age < 60000
  } catch { /* Storage may be disabled. */ }
  if (!kind) return
  if (!arrived && document.referrer) {
    try {
      const ref = new URL(document.referrer)
      const entry = match ? `/s/${kind}/${match[2]}` : `/s/${kind}`
      arrived = ref.origin === location.origin && ref.pathname === entry
    } catch { /* Never send a raw referrer. */ }
  }
  if (arrived) trackShare('share_clicks', kind)
}
