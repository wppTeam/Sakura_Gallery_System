interface AuthorFields {
  author?: unknown
  uploader_display_name?: unknown
  uploader_name?: unknown
  uploader_username?: unknown
}

export function resolveAuthorName(item?: AuthorFields | null): string {
  for (const field of [item?.author, item?.uploader_display_name, item?.uploader_name, item?.uploader_username]) {
    const name = typeof field === 'string' ? field.trim() : ''
    if (name && name !== '未知') return name
  }
  return '校园创作者'
}

export function resolveAuthorInitial(item?: AuthorFields | null): string {
  return Array.from(resolveAuthorName(item))[0]!
}
