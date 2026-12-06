const NOTION_SOURCE_PREFIX = "notion:";
const UUID = /^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$/;

export function isNotionId(id: string) {
  return id.length === 36 && UUID.test(id);
}

export function notionPageId(sourceId: string): string | undefined {
  if (!sourceId.startsWith(NOTION_SOURCE_PREFIX)) return;
  const pageId = sourceId.slice(NOTION_SOURCE_PREFIX.length);
  return isNotionId(pageId) ? pageId : undefined;
}
