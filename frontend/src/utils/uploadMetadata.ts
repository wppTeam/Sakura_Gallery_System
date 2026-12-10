import type { TaxonomyFacet, TaxonomyNode } from '../api/taxonomy'
import type { UploadPreflightResponse } from '../types/photo'

export interface PhotoMetadataForm {
  title: string | null
  author: string | null
  season: string | null
  category: string | null
  campus: string | null
  classifications: Record<string, number | number[]>
  description: string | null
}

export function createMetadata(source?: Partial<PhotoMetadataForm>): PhotoMetadataForm {
  return {
    title: source?.title ?? null,
    author: source?.author ?? null,
    season: source?.season ?? null,
    category: source?.category ?? null,
    campus: source?.campus ?? null,
    classifications: { ...(source?.classifications ?? {}) },
    description: source?.description ?? null,
  }
}

function findNode(nodes: TaxonomyNode[], value: string): TaxonomyNode | null {
  const normalized = value.trim().toLowerCase()
  for (const node of nodes) {
    if (!node.is_active || node.is_selectable === false) continue
    const candidates = [node.name, node.key, ...(node.aliases || []).map(alias => alias.alias)]
    if (candidates.some(candidate => candidate.trim().toLowerCase() === normalized)) return node
    const child = findNode(node.children || [], value)
    if (child) return child
  }
  return null
}

export function applyPreflightSuggestions(
  current: PhotoMetadataForm,
  currentTags: string[],
  response: UploadPreflightResponse,
  facets: TaxonomyFacet[],
): { metadata: PhotoMetadataForm; tags: string[] } {
  const metadata = createMetadata(current)
  const suggestions = response.suggestions
  if (response.status !== 'completed' || !suggestions) return { metadata, tags: [...currentTags] }

  if (!metadata.title?.trim() && suggestions.title?.trim()) {
    metadata.title = suggestions.title.trim().slice(0, 200)
  }
  if (!metadata.description?.trim() && suggestions.description?.trim()) {
    metadata.description = suggestions.description.trim().slice(0, 500)
  }
  const tags = [...currentTags]
  for (const tag of suggestions.tags || []) {
    const cleaned = tag.trim()
    if (cleaned && !tags.some(existing => existing.toLowerCase() === cleaned.toLowerCase())) {
      tags.push(cleaned.slice(0, 20))
    }
  }

  for (const [facetKey, rawValue] of Object.entries(suggestions.facets || {})) {
    if (!rawValue || metadata.classifications[facetKey] !== undefined) continue
    const facet = facets.find(item => item.key === facetKey)
    if (!facet) continue
    const node = findNode(facet.nodes, rawValue)
    if (!node) continue
    metadata.classifications[facetKey] = facet.selection_mode === 'multiple' ? [node.id] : node.id
  }
  return { metadata, tags: tags.slice(0, 10) }
}
