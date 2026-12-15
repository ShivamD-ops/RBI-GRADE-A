export type CardType = 'fact' | 'question' | 'concept' | 'formula' | 'definition' | 'list' | 'note' | 'rule' | 'shortcut' | 'example' | 'comparison' | 'exception' | 'process' | 'theorem' | 'trick' | 'table' | 'strategy' | 'grammar' | 'vocabulary' | 'reading comprehension' | 'critical reasoning' | 'para jumble' | 'fillers' | 'para completion' | 'error spotting' | 'cloze' | 'sentence improvement' | 'method' | 'connectors' | 'word usage';
export type Difficulty = 'easy' | 'medium' | 'hard';

export interface Category {
  id: string;
  name: string;
  parentId?: string;
}

export interface RevisionCard {
  id: string;
  category: string;
  content: string;
  title?: string;
  type?: CardType;
  highlights?: string[];
  explanation?: string;
  question?: string;
  answer?: string;
  date?: string;
  source?: string;
  tags?: string[];
  difficulty?: Difficulty;
  sourceCardId?: string;
  atomIndex?: number;
  atomCount?: number;
  atomField?: 'content' | 'question' | 'answer' | 'highlight' | 'explanation';
}

export interface RevisionStatus {
  revised: boolean;
  revisionCount: number;
  lastRevised: string | null;
  bookmarked: boolean;
  difficult: boolean;
  nextReviewAt: string | null;
}

export interface RevisionDocument {
  categories: Category[];
  cards: RevisionCard[];
  sourceCards?: RevisionCard[];
}

export interface AppData extends RevisionDocument {
  version: 1;
  progress: Record<string, RevisionStatus>;
  theme: 'dark' | 'light';
}
