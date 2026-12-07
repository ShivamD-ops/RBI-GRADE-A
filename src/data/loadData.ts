import type { AppData, Category, RevisionCard, RevisionDocument, RevisionStatus } from '../types';

const bundledFiles = import.meta.glob<RevisionDocument>('./*.json', {
  eager: true,
  import: 'default',
});

export const emptyStatus = (): RevisionStatus => ({
  revised: false,
  revisionCount: 0,
  lastRevised: null,
  bookmarked: false,
  difficult: false,
  nextReviewAt: null,
});

function object(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}

function validateDocument(value: unknown, source: string): RevisionDocument {
  if (!object(value) || !Array.isArray(value.categories) || !Array.isArray(value.cards)) {
    throw new Error(`${source}: expected { "categories": [], "cards": [] }.`);
  }

  const categoryIds = new Set<string>();
  const categories = value.categories.map((item, index): Category => {
    if (!object(item) || typeof item.id !== 'string' || !item.id.trim() || typeof item.name !== 'string' || !item.name.trim()) {
      throw new Error(`${source}: category ${index + 1} needs a non-empty id and name.`);
    }
    if (item.parentId !== undefined && (typeof item.parentId !== 'string' || !item.parentId.trim())) {
      throw new Error(`${source}: category "${item.id}" has an invalid parent ID.`);
    }
    if (categoryIds.has(item.id)) throw new Error(`${source}: duplicate category ID "${item.id}".`);
    categoryIds.add(item.id);
    return { id: item.id, name: item.name.trim(), ...(typeof item.parentId === 'string' ? { parentId: item.parentId } : {}) };
  });
  for (const category of categories) {
    if (category.parentId && (!categoryIds.has(category.parentId) || category.parentId === category.id || categories.find((item) => item.id === category.parentId)?.parentId)) {
      throw new Error(`${source}: category "${category.id}" has an invalid parent category.`);
    }
  }

  const cardIds = new Set<string>();
  const cards = value.cards.map((item, index): RevisionCard => {
    if (!object(item) || typeof item.id !== 'string' || !item.id.trim() || typeof item.category !== 'string' || !categoryIds.has(item.category) || typeof item.content !== 'string') {
      throw new Error(`${source}: card ${index + 1} needs a unique id, a category in this file, and content.`);
    }
    if (cardIds.has(item.id)) throw new Error(`${source}: duplicate card ID "${item.id}".`);
    cardIds.add(item.id);
    if (item.title !== undefined && typeof item.title !== 'string') throw new Error(`${source}: card "${item.id}" has an invalid title.`);
    for (const field of ['highlights', 'tags']) {
      if (item[field] !== undefined && (!Array.isArray(item[field]) || item[field].some((entry) => typeof entry !== 'string'))) {
        throw new Error(`${source}: card "${item.id}" has an invalid ${field} list.`);
      }
    }
    for (const field of ['explanation', 'question', 'answer', 'date', 'source']) {
      if (item[field] !== undefined && typeof item[field] !== 'string') throw new Error(`${source}: card "${item.id}" has an invalid ${field}.`);
    }
    if (item.difficulty !== undefined && !['easy', 'medium', 'hard'].includes(String(item.difficulty))) {
      throw new Error(`${source}: card "${item.id}" has an invalid difficulty.`);
    }
    if (item.type !== undefined && !['fact', 'question', 'concept', 'formula', 'definition', 'list', 'note', 'rule', 'shortcut', 'example', 'comparison', 'exception', 'process', 'theorem', 'trick', 'table', 'strategy', 'grammar', 'vocabulary', 'reading comprehension', 'critical reasoning', 'para jumble', 'fillers', 'para completion', 'error spotting', 'cloze', 'sentence improvement', 'method', 'connectors', 'word usage'].includes(String(item.type))) {
      throw new Error(`${source}: card "${item.id}" has an invalid type.`);
    }
    const card: RevisionCard = { id: item.id, category: item.category, content: item.content };
    for (const field of ['title', 'explanation', 'question', 'answer', 'date', 'source'] as const) {
      if (typeof item[field] === 'string' && item[field]) card[field] = item[field];
    }
    if (item.type) card.type = item.type as RevisionCard['type'];
    if (item.difficulty) card.difficulty = item.difficulty as RevisionCard['difficulty'];
    if (Array.isArray(item.highlights)) card.highlights = item.highlights as string[];
    if (Array.isArray(item.tags)) card.tags = item.tags as string[];
    return card;
  });

  return { categories, cards };
}

function uniqueId(original: string, source: string, used: Set<string>) {
  const file = source.split('/').pop()?.replace(/\.json$/i, '') || 'data';
  const base = `${file}__${original}`;
  let candidate = base;
  let suffix = 2;
  while (used.has(candidate)) candidate = `${base}__${suffix++}`;
  return candidate;
}

export function combineDocuments(files: Record<string, unknown>): RevisionDocument {
  const categories: Category[] = [];
  const cards: RevisionCard[] = [];
  const categoryIds = new Set<string>();
  const cardIds = new Set<string>();

  for (const source of Object.keys(files).sort((a, b) => a.localeCompare(b))) {
    const document = validateDocument(files[source], source.replace(/^\.\//, ''));
    const fileName = source.split('/').pop()?.replace(/\.json$/i, '') || 'data';
    const groupId = uniqueId('source', source, categoryIds);
    categoryIds.add(groupId);
    categories.push({ id: groupId, name: fileName });
    const categoryMap = new Map<string, string>();
    for (const category of document.categories) {
      const id = categoryIds.has(category.id) ? uniqueId(category.id, source, categoryIds) : category.id;
      categoryIds.add(id);
      categoryMap.set(category.id, id);
      categories.push({ ...category, id, parentId: groupId });
    }
    for (const card of document.cards) {
      const id = cardIds.has(card.id) ? uniqueId(card.id, source, cardIds) : card.id;
      cardIds.add(id);
      cards.push({ ...card, id, category: categoryMap.get(card.category)! });
    }
  }

  return { categories, cards };
}

export const defaultDocument = combineDocuments(bundledFiles as Record<string, unknown>);

if (import.meta.hot) {
  // A JSON glob change needs a fresh startup merge against browser-saved data.
  import.meta.hot.accept(() => window.location.reload());
}

export function validateImport(value: unknown): RevisionDocument & { progress?: Record<string, RevisionStatus> } {
  if (!object(value)) throw new Error('This file must contain a JSON object.');
  const document = validateDocument({ categories: value.categories, cards: value.cards }, 'Import');
  let progress: Record<string, RevisionStatus> | undefined;
  if (value.progress !== undefined) {
    if (!object(value.progress)) throw new Error('Import: progress must be an object keyed by card ID.');
    progress = {};
    const cardIds = new Set(document.cards.map((card) => card.id));
    for (const [id, raw] of Object.entries(value.progress)) {
      if (!cardIds.has(id)) continue;
      if (!object(raw)) throw new Error(`Import: revision status for "${id}" must be an object.`);
      const status = { ...emptyStatus(), ...raw };
      if (typeof status.revised !== 'boolean' || typeof status.bookmarked !== 'boolean' || typeof status.difficult !== 'boolean' || !Number.isInteger(status.revisionCount) || Number(status.revisionCount) < 0) {
        throw new Error(`Import: revision status for "${id}" has invalid flags or revision count.`);
      }
      if (status.lastRevised !== null && typeof status.lastRevised !== 'string') throw new Error(`Import: last revised date for "${id}" must be a string or null.`);
      if (status.nextReviewAt !== null && typeof status.nextReviewAt !== 'string') throw new Error(`Import: next review date for "${id}" must be a string or null.`);
      progress[id] = status as RevisionStatus;
    }
  }
  return { ...document, ...(progress ? { progress } : {}) };
}

export function makeAppData(document: RevisionDocument, theme: AppData['theme'] = 'dark', progress: AppData['progress'] = {}): AppData {
  const validIds = new Set(document.cards.map((card) => card.id));
  const cleanProgress = Object.fromEntries(Object.entries(progress).filter(([id]) => validIds.has(id)));
  return {
    version: 1,
    categories: document.categories,
    cards: document.cards,
    progress: cleanProgress,
    theme,
  };
}

const bundledIdsKey = 'reels-revision-bundled-v1';

export function mergeBundledLibrary(saved: AppData | null): AppData {
  let seenCards = new Set<string>();
  let seenCategories = new Set<string>();
  try {
    const raw = localStorage.getItem(bundledIdsKey);
    if (raw) {
      const parsed: unknown = JSON.parse(raw);
      if (object(parsed)) {
        if (Array.isArray(parsed.cards)) seenCards = new Set(parsed.cards.filter((id): id is string => typeof id === 'string'));
        if (Array.isArray(parsed.categories)) seenCategories = new Set(parsed.categories.filter((id): id is string => typeof id === 'string'));
      }
    }
  } catch {
    // A missing or invalid manifest means the current bundled data is new.
  }

  const bundledCards = new Map(defaultDocument.cards.map((card) => [card.id, card]));
  const bundledCategories = new Map(defaultDocument.categories.map((category) => [category.id, category]));
  const savedCards = new Map((saved?.cards ?? []).map((card) => [card.id, card]));
  const customCards = (saved?.cards ?? []).filter((card) => !seenCards.has(card.id) && !bundledCards.has(card.id));
  const cards = [
    ...defaultDocument.cards.filter((card) => savedCards.has(card.id) || !seenCards.has(card.id)),
    ...customCards,
  ];
  const customCategoryIds = new Set(customCards.map((card) => card.category));
  const categories = [
    ...(saved?.categories ?? []).filter((category) => !seenCategories.has(category.id) && !bundledCategories.has(category.id) || customCategoryIds.has(category.id) && !bundledCategories.has(category.id)),
    ...defaultDocument.categories,
  ];

  const merged = makeAppData({ categories, cards }, saved?.theme ?? 'dark', saved?.progress ?? {});
  try {
    localStorage.setItem(bundledIdsKey, JSON.stringify({
      cards: defaultDocument.cards.map((card) => card.id),
      categories: defaultDocument.categories.map((category) => category.id),
    }));
  } catch {
    // The bundled library remains visible even if browser storage is full.
  }
  return merged;
}

export function readSavedData(key: string): AppData | null {
  try {
    const raw = localStorage.getItem(key);
    if (!raw) return null;
    const parsed: unknown = JSON.parse(raw);
    return makeAppData(validateImport(parsed), object(parsed) && parsed.theme === 'light' ? 'light' : 'dark', object(parsed) && object(parsed.progress) ? parsed.progress as Record<string, RevisionStatus> : {});
  } catch {
    return null;
  }
}
