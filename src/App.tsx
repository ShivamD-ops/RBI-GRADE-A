import { useEffect, useMemo, useRef, useState, type FormEvent, type ReactNode } from 'react';
import {
  ArrowDown, ArrowRight, ArrowUp, Bookmark, Check, ChevronDown, ChevronRight,
  CircleHelp, Copy, Download, FileDown, FileUp, Filter, Layers3, LayoutGrid, ListChecks, Moon,
  MoreHorizontal, Pause, Pencil, Play, Plus, RotateCcw, Search, Settings2, Shuffle, SkipForward,
  Sun, Trash2, X, Zap,
} from 'lucide-react';
import type { AppData, CardType, Category, Difficulty, RevisionCard, RevisionDocument, RevisionStatus } from './types';
import { defaultDocument, emptyStatus, makeAppData, mergeBundledLibrary, validateImport } from './data/loadData';
import { loadLibrary, saveLibrary } from './data/storage';

const STORAGE_KEY = 'reels-revision-v1';
type View = 'home' | 'categories' | 'common' | 'bookmarks' | 'manage';
type FeedMode = 'all' | 'random' | 'unrevised' | 'difficult' | 'bookmarked' | 'recent' | 'due';
type StudyPresentation = 'card' | 'table' | 'math';
type MotionMode = 'full' | 'low' | 'off';
type Modal = { kind: 'card'; card?: RevisionCard; categoryId?: string } | { kind: 'category'; category?: Category } | { kind: 'delete-category'; category: Category } | { kind: 'import'; document: RevisionDocument & { progress?: Record<string, RevisionStatus> } } | null;
const MOTION_STORAGE_KEY = 'reels-revision-motion-v1';

const navigation: { id: View; label: string; icon: typeof Layers3 }[] = [
  { id: 'home', label: 'Home', icon: Layers3 },
  { id: 'categories', label: 'Categories', icon: LayoutGrid },
  { id: 'common', label: 'Common', icon: Shuffle },
  { id: 'bookmarks', label: 'Saved', icon: Bookmark },
  { id: 'manage', label: 'Manage', icon: ListChecks },
];

const cardTypes: { value: CardType; label: string }[] = [
  { value: 'fact', label: 'Fact' }, { value: 'question', label: 'Question & answer' }, { value: 'concept', label: 'Concept' },
  { value: 'formula', label: 'Formula' }, { value: 'definition', label: 'Definition' }, { value: 'list', label: 'List' }, { value: 'note', label: 'Note' },
  { value: 'rule', label: 'Rule' }, { value: 'shortcut', label: 'Shortcut' }, { value: 'example', label: 'Example' }, { value: 'comparison', label: 'Comparison' },
  { value: 'exception', label: 'Exception' }, { value: 'process', label: 'Process' }, { value: 'theorem', label: 'Theorem' }, { value: 'trick', label: 'Trick' }, { value: 'table', label: 'Table' },
  { value: 'strategy', label: 'Strategy' }, { value: 'grammar', label: 'Grammar' }, { value: 'vocabulary', label: 'Vocabulary' },
  { value: 'reading comprehension', label: 'Reading comprehension' }, { value: 'critical reasoning', label: 'Critical reasoning' },
  { value: 'para jumble', label: 'Para jumble' }, { value: 'fillers', label: 'Fillers' }, { value: 'para completion', label: 'Para completion' },
  { value: 'error spotting', label: 'Error spotting' }, { value: 'cloze', label: 'Cloze' }, { value: 'sentence improvement', label: 'Sentence improvement' },
  { value: 'method', label: 'Method' }, { value: 'connectors', label: 'Connectors' }, { value: 'word usage', label: 'Word usage' },
];

function uid(prefix: string) {
  return `${prefix}_${crypto.randomUUID().replaceAll('-', '').slice(0, 12)}`;
}

function statusFor(data: AppData, cardId: string) {
  return data.progress[cardId] ?? emptyStatus();
}

function categoryLabel(categories: Category[], id: string) {
  const category = categories.find((item) => item.id === id);
  const parent = category?.parentId ? categories.find((item) => item.id === category.parentId) : undefined;
  return category ? parent ? `${parent.name} / ${category.name}` : category.name : 'Unsorted';
}

function categoryCardCount(cards: RevisionCard[], categories: Category[], category: Category) {
  const ids = new Set(category.parentId ? [category.id] : [category.id, ...categories.filter((item) => item.parentId === category.id).map((item) => item.id)]);
  return cards.filter((card) => ids.has(card.category)).length;
}

function initialMotionMode(): MotionMode {
  try {
    const saved = localStorage.getItem(MOTION_STORAGE_KEY);
    if (saved === 'full' || saved === 'low' || saved === 'off') return saved;
  } catch { /* Use the device preference when storage is unavailable. */ }
  return window.matchMedia('(prefers-reduced-motion: reduce)').matches ? 'low' : 'full';
}

function splitContent(content: string) {
  return content.match(/[^.!?\n]+[.!?]+(?:\s+|$)|[^\n.!?]+|\n+/g) ?? [content];
}

function hasMathematicalNotation(card: RevisionCard) {
  return card.type === 'formula' || /[=≡≤≥±×÷√∑∏^_⁰¹²³⁴⁵⁶⁷⁸⁹₀₁₂₃₄₅₆₇₈₉]|\\[()[\]]|\\(?:d?frac|tfrac|sqrt|times|cdot|div|ge|le|neq|approx|equiv|pm|mp|to|rightarrow|sum|prod)\b|\w\s*[+−]\s*\w/.test(`${card.title ?? ''}\n${card.content}\n${card.answer ?? ''}`);
}

function renderMathText(text: string): ReactNode {
  const normalized = text.replace(/\\(?:left|right)\s*/g, '').replace(/\\[()[\]]/g, '');
  const nodes: ReactNode[] = [];
  let index = 0;
  const symbols: Record<string, string> = {
    times: '×', cdot: '·', div: '÷', ge: '≥', geq: '≥', le: '≤', leq: '≤', neq: '≠', ne: '≠', approx: '≈', equiv: '≡', pm: '±', mp: '∓',
    to: '→', rightarrow: '→', leftarrow: '←', Rightarrow: '⇒', Leftarrow: '⇐', in: '∈', notin: '∉', therefore: '∴', because: '∵',
    alpha: 'α', beta: 'β', gamma: 'γ', theta: 'θ', pi: 'π', infty: '∞', sum: '∑', prod: '∏', int: '∫', partial: '∂', percent: '%',
  };

  function readGroup(source: string, start: number, open = '{', close = '}'): { value: string; end: number } | null {
    let cursor = start;
    while (/\s/.test(source[cursor] ?? '') && cursor < source.length) cursor += 1;
    if (source[cursor] !== open) return null;
    let depth = 1;
    for (let end = cursor + 1; end < source.length; end += 1) {
      if (source[end] === open) depth += 1;
      else if (source[end] === close) depth -= 1;
      if (depth === 0) return { value: source.slice(cursor + 1, end), end: end + 1 };
    }
    return null;
  }

  function readArgument(source: string, start: number): { value: string; end: number } | null {
    let cursor = start;
    while (/\s/.test(source[cursor] ?? '') && cursor < source.length) cursor += 1;
    const grouped = readGroup(source, cursor);
    if (grouped) return grouped;
    const match = source.slice(cursor).match(/^(?:\\[A-Za-z]+|[A-Za-z0-9]+|.)/);
    return match ? { value: match[0], end: cursor + match[0].length } : null;
  }

  for (let cursor = 0; cursor < normalized.length;) {
    const character = normalized[cursor];
    if (character === '^' || character === '_') {
      const argument = readArgument(normalized, cursor + 1);
      if (argument) {
        const Tag = character === '^' ? 'sup' : 'sub';
        nodes.push(<Tag key={`${character === '^' ? 'sup' : 'sub'}-${index++}`}>{renderMathText(argument.value)}</Tag>);
        cursor = argument.end;
        continue;
      }
    }
    if (character === '\\') {
      const commandMatch = normalized.slice(cursor + 1).match(/^[A-Za-z]+|^./);
      if (commandMatch) {
        const command = commandMatch[0];
        const commandEnd = cursor + 1 + command.length;
        if (command === 'frac' || command === 'dfrac' || command === 'tfrac') {
          const numerator = readArgument(normalized, commandEnd);
          const denominator = numerator ? readArgument(normalized, numerator.end) : null;
          if (numerator && denominator) {
            nodes.push(<span className="math-fraction" key={`frac-${index++}`}><span>{renderMathText(numerator.value)}</span><span>{renderMathText(denominator.value)}</span></span>);
            cursor = denominator.end;
            continue;
          }
        }
        if (command === 'sqrt') {
          let argumentStart = commandEnd;
          const rootIndex = readGroup(normalized, argumentStart, '[', ']');
          const root = readArgument(normalized, rootIndex?.end ?? commandEnd);
          if (root) {
            nodes.push(<span className="math-root" key={`root-${index++}`}>{rootIndex && <sup>{renderMathText(rootIndex.value)}</sup>}<span aria-hidden="true">√</span><span>{renderMathText(root.value)}</span></span>);
            cursor = root.end;
            continue;
          }
        }
        if (command === 'text') {
          const argument = readArgument(normalized, commandEnd);
          if (argument) {
            nodes.push(<span key={`text-${index++}`}>{argument.value}</span>);
            cursor = argument.end;
            continue;
          }
        }
        if (command === 'pmod') {
          const argument = readArgument(normalized, commandEnd);
          if (argument) {
            nodes.push(` mod ${argument.value}`);
            cursor = argument.end;
            continue;
          }
        }
        if (symbols[command]) {
          nodes.push(symbols[command]);
          cursor = commandEnd;
          continue;
        }
        nodes.push(`\\${command}`);
        cursor = commandEnd;
        continue;
      }
    }
    let end = cursor + 1;
    while (end < normalized.length && normalized[end] !== '^' && normalized[end] !== '_' && normalized[end] !== '\\') end += 1;
    nodes.push(normalized.slice(cursor, end));
    cursor = end;
  }
  return nodes.length ? nodes : normalized;
}

function atomContext(card: RevisionCard) {
  if (!card.sourceCardId) return '';
  const order = card.atomIndex !== undefined && card.atomCount !== undefined ? ` · ${card.atomIndex} of ${card.atomCount}` : '';
  const fieldLabel = card.atomField === 'highlight' ? 'example' : card.atomField;
  const field = fieldLabel ? ` · ${fieldLabel}` : '';
  return `Original note${order}${field}`;
}

function OriginalNoteDisclosure({ sourceCard, className = '' }: { sourceCard?: RevisionCard; className?: string }) {
  if (!sourceCard) return null;
  return <details className={`original-note-disclosure ${className}`}>
    <summary>Original note</summary>
    <div className="original-note-body">
      {sourceCard.title && <h4>{sourceCard.title}</h4>}
      <p className="original-note-content">{sourceCard.content}</p>
      {sourceCard.question && <p><strong>Question:</strong> {sourceCard.question}</p>}
      {sourceCard.answer && <p><strong>Answer:</strong> {sourceCard.answer}</p>}
      {sourceCard.highlights?.length ? <ul>{sourceCard.highlights.map((highlight, index) => <li key={`${sourceCard.id}-original-highlight-${index}`}>{highlight}</li>)}</ul> : null}
      {sourceCard.explanation && <p><strong>Explanation:</strong> {sourceCard.explanation}</p>}
      {sourceCard.date && <p><strong>Date:</strong> {sourceCard.date}</p>}
      {sourceCard.source && <p><strong>Source:</strong> {sourceCard.source}</p>}
      {sourceCard.tags?.length ? <p><strong>Tags:</strong> {sourceCard.tags.join(', ')}</p> : null}
    </div>
  </details>;
}

function saveFile(data: unknown, name: string) {
  const url = URL.createObjectURL(new Blob([JSON.stringify(data, null, 2)], { type: 'application/json' }));
  const link = document.createElement('a');
  link.href = url;
  link.download = name;
  link.click();
  URL.revokeObjectURL(url);
}

function IconButton({ label, onClick, children, className = '' }: { label: string; onClick: () => void; children: ReactNode; className?: string }) {
  return <button type="button" className={`icon-button ${className}`} aria-label={label} title={label} onClick={onClick}>{children}</button>;
}

function Feed({
  cards, categories, data, motion, paused, replayKey, skipKey, onStatus, onEdit, onDelete, onClearFilters, onOpenSettings,
}: {
  cards: RevisionCard[]; categories: Category[]; data: AppData;
  motion: MotionMode; paused: boolean; replayKey: number; skipKey: number;
  onStatus: (id: string, update: Partial<RevisionStatus>) => void;
  onEdit: (card: RevisionCard) => void; onDelete: (card: RevisionCard) => void;
  onClearFilters: () => void; onOpenSettings: () => void;
}) {
  const viewport = useRef<HTMLDivElement>(null);
  const [range, setRange] = useState<[number, number]>([0, Math.min(5, cards.length)]);
  const [position, setPosition] = useState(0);
  const [tableLimit, setTableLimit] = useState(100);
  const [pendingTableIndex, setPendingTableIndex] = useState<number | null>(null);
  const [viewportHeight, setViewportHeight] = useState(520);
  const [answerOpen, setAnswerOpen] = useState(false);
  const [showMenu, setShowMenu] = useState(false);
  const [presentation, setPresentation] = useState<StudyPresentation>('card');
  const [reveal, setReveal] = useState({ titleChars: 0, bodyChunks: 0, highlightCount: 0, showExplanation: false, complete: false });
  const frame = useRef(0);
  const sourceCards = data.sourceCards ?? [];
  const sourceCardsById = useMemo(() => new Map(sourceCards.map((card) => [card.id, card])), [sourceCards]);
  const idsKey = cards.map((card) => card.id).join('\u0000');
  const activeCard = cards[position];
  const activeChunks = useMemo(() => activeCard ? splitContent(activeCard.content) : [], [activeCard?.id, activeCard?.content]);

  useEffect(() => {
    setAnswerOpen(false);
    setReveal(motion === 'full'
      ? { titleChars: 0, bodyChunks: 0, highlightCount: 0, showExplanation: false, complete: false }
      : { titleChars: activeCard?.title?.length ?? 0, bodyChunks: activeChunks.length, highlightCount: activeCard?.highlights?.length ?? 0, showExplanation: true, complete: true });
  }, [activeCard?.id, activeCard?.content, activeCard?.title, activeCard?.highlights?.length, replayKey, motion]);

  useEffect(() => {
    if (!skipKey || !activeCard) return;
    setReveal({ titleChars: activeCard.title?.length ?? 0, bodyChunks: activeChunks.length, highlightCount: activeCard.highlights?.length ?? 0, showExplanation: true, complete: true });
  }, [skipKey]);

  useEffect(() => {
    if (!activeCard || motion !== 'full' || paused || reveal.complete) return;
    const titleLength = activeCard.title?.length ?? 0;
    const highlightLength = activeCard.highlights?.length ?? 0;
    const delay = reveal.titleChars < titleLength ? 24 : reveal.bodyChunks < activeChunks.length ? 65 : reveal.highlightCount < highlightLength ? 105 : 180;
    const timer = window.setTimeout(() => setReveal((current) => {
      if (current.titleChars < titleLength) return { ...current, titleChars: current.titleChars + 1 };
      if (current.bodyChunks < activeChunks.length) return { ...current, bodyChunks: current.bodyChunks + 1 };
      if (current.highlightCount < highlightLength) return { ...current, highlightCount: current.highlightCount + 1 };
      if (activeCard.explanation && !current.showExplanation) return { ...current, showExplanation: true };
      return { ...current, complete: true };
    }), delay);
    return () => window.clearTimeout(timer);
  }, [activeCard?.id, activeCard?.title, activeCard?.explanation, activeCard?.highlights?.length, activeChunks.length, motion, paused, reveal]);

  useEffect(() => {
    const element = viewport.current;
    if (!element) return;
    const resize = new ResizeObserver(() => setViewportHeight(element.clientHeight));
    resize.observe(element);
    setViewportHeight(element.clientHeight);
    return () => resize.disconnect();
  }, []);

  useEffect(() => {
    setRange([0, Math.min(5, cards.length)]);
    setTableLimit(100);
    setPendingTableIndex(null);
    setPosition(0);
    setAnswerOpen(false);
    if (viewport.current) viewport.current.scrollTop = 0;
  }, [idsKey]);

  useEffect(() => {
    if (presentation !== 'table' || pendingTableIndex === null || pendingTableIndex >= tableLimit) return;
    const row = viewport.current?.querySelector<HTMLElement>(`[data-study-index="${pendingTableIndex}"]`);
    if (!row) return;
    row.scrollIntoView({ behavior: 'smooth', block: 'center' });
    setPendingTableIndex(null);
  }, [presentation, tableLimit, pendingTableIndex]);

  function onScroll() {
    if (frame.current) return;
    frame.current = requestAnimationFrame(() => {
      frame.current = 0;
      if (!viewport.current || !cards.length) return;
      if (presentation === 'table') {
        const bounds = viewport.current.getBoundingClientRect();
        const center = bounds.top + bounds.height / 2;
        const rows = Array.from(viewport.current.querySelectorAll<HTMLElement>('[data-study-index]'));
        let closest = position;
        let distance = Number.POSITIVE_INFINITY;
        for (const row of rows) {
          const rowCenter = row.getBoundingClientRect().top + row.getBoundingClientRect().height / 2;
          const nextDistance = Math.abs(rowCenter - center);
          if (nextDistance < distance) {
            closest = Number(row.dataset.studyIndex);
            distance = nextDistance;
          }
        }
        setPosition(closest);
        return;
      }
      const height = viewport.current.clientHeight;
      const index = Math.min(cards.length - 1, Math.max(0, Math.round(viewport.current.scrollTop / height)));
      const start = Math.max(0, index - 2);
      const end = Math.min(cards.length, index + 3);
      setPosition(index);
      setRange((current) => current[0] === start && current[1] === end ? current : [start, end]);
    });
  }

  function goTo(index: number) {
    if (!viewport.current || !cards.length) return;
    const target = Math.max(0, Math.min(cards.length - 1, index));
    if (presentation === 'table') {
      if (target >= tableLimit) setTableLimit(Math.min(cards.length, Math.ceil((target + 1) / 100) * 100));
      setPendingTableIndex(target);
      return;
    }
    viewport.current.scrollTo({ top: target * viewport.current.clientHeight, behavior: 'smooth' });
  }

  function changePresentation(next: StudyPresentation) {
    if (next === presentation) return;
    setPresentation(next);
    setAnswerOpen(false);
    if (next === 'table' && position >= tableLimit) setTableLimit(Math.min(cards.length, Math.ceil((position + 1) / 100) * 100));
    setPendingTableIndex(next === 'table' ? position : null);
    requestAnimationFrame(() => {
      const element = viewport.current;
      if (!element) return;
      if (next !== 'table') {
        const start = Math.max(0, position - 2);
        setRange([start, Math.min(cards.length, position + 3)]);
        element.scrollTo({ top: position * element.clientHeight });
      }
    });
  }

  useEffect(() => {
    function onKey(event: KeyboardEvent) {
      if (event.target instanceof HTMLInputElement || event.target instanceof HTMLTextAreaElement || event.target instanceof HTMLSelectElement) return;
      if (event.key === 'ArrowDown' || event.key.toLowerCase() === 'j') { event.preventDefault(); goTo(position + 1); }
      if (event.key === 'ArrowUp' || event.key.toLowerCase() === 'k') { event.preventDefault(); goTo(position - 1); }
    }
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [position, cards.length, presentation]);

  if (!cards.length) return <div className="empty-feed"><div className="empty-mark"><Layers3 size={22} /></div><h2>{data.cards.length ? 'No cards match this mix' : 'No cards in this library yet'}</h2><p>{data.cards.length ? 'Try another revision mode, search, or category selection.' : 'Add a card or import a JSON collection to get started.'}</p>{data.cards.length > 0 && <button className="primary-button" onClick={onClearFilters}>Show all cards</button>}<button className="empty-settings" onClick={onOpenSettings}><Settings2 size={15} />Open settings</button></div>;

  const height = viewportHeight;
  return <div className={`feed-shell study-view-${presentation}`}>
    <div className="study-view-switch" role="group" aria-label="Study view">
      {([
        ['card', 'Cards'], ['table', 'Table'], ['math', 'Math'],
      ] as const).map(([value, label]) => <button key={value} type="button" aria-pressed={presentation === value} className={presentation === value ? 'active' : ''} onClick={() => changePresentation(value)}>{label}</button>)}
    </div>
    <div className="feed-topline"><span className="feed-counter">{String(position + 1).padStart(2, '0')} <span>/ {String(cards.length).padStart(2, '0')}</span></span><div className="feed-meter"><span style={{ width: `${((position + 1) / cards.length) * 100}%` }} /></div><div className="feed-keyhint"><ArrowUp size={13} /><ArrowDown size={13} /><span>to move</span></div></div>
    <div className={`feed-viewport ${presentation === 'table' ? 'revision-table-viewport' : ''}`} ref={viewport} onScroll={onScroll}>
      {presentation === 'table' ? <div className="revision-table-wrap">
        <table className="revision-table">
          <thead><tr><th scope="col">Topic</th><th scope="col">Rule, example, or note</th><th scope="col">Question and answer</th><th scope="col"><span className="sr-only">Card actions</span></th></tr></thead>
          <tbody>{cards.slice(0, tableLimit).map((card, index) => {
            const status = statusFor(data, card.id);
            const originalCard = card.sourceCardId ? sourceCardsById.get(card.sourceCardId) : undefined;
            return <tr key={card.id} data-study-index={index} className={index === position ? 'is-current' : ''} aria-current={index === position ? 'true' : undefined}>
              <th scope="row">
                <button type="button" className="revision-table-title" onClick={() => goTo(index)}>{card.title || `Card ${index + 1}`}</button>
                <span className="revision-table-category">{categoryLabel(categories, card.category)}</span>
                {card.type && <span className="revision-table-type">{card.type}</span>}
                {atomContext(card) && <span className="revision-table-atom-context">{atomContext(card)}</span>}
                {card.source && <span className="revision-table-source">{card.source}</span>}
                {card.tags?.length ? <span className="revision-table-tags">{card.tags.map((tag) => `#${tag}`).join(' ')}</span> : null}
              </th>
              <td>
                <p className={`revision-table-content ${hasMathematicalNotation(card) ? 'contains-math' : ''}`}>{hasMathematicalNotation(card) ? renderMathText(card.content) : card.content}</p>
                {card.highlights?.length ? <ul className="revision-table-highlights">{card.highlights.map((highlight, i) => <li key={`${card.id}-highlight-${i}`}>{hasMathematicalNotation(card) ? renderMathText(highlight) : highlight}</li>)}</ul> : null}
                {card.explanation && <p className="revision-table-explanation"><strong>In context:</strong> {hasMathematicalNotation(card) ? renderMathText(card.explanation) : card.explanation}</p>}
                <OriginalNoteDisclosure sourceCard={originalCard} className="table-original-note" />
              </td>
              <td>
                {card.question && <p className="revision-table-question"><strong>Question:</strong> {hasMathematicalNotation(card) ? renderMathText(card.question) : card.question}</p>}
                {card.answer && <p className="revision-table-answer"><strong>Answer:</strong> {hasMathematicalNotation(card) ? renderMathText(card.answer) : card.answer}</p>}
              </td>
              <td><div className="revision-table-actions">
                <IconButton label={status.bookmarked ? 'Remove bookmark' : 'Bookmark'} onClick={() => onStatus(card.id, { bookmarked: !status.bookmarked })}><Bookmark size={16} fill={status.bookmarked ? 'currentColor' : 'none'} /></IconButton>
                <IconButton label="Open settings" onClick={onOpenSettings}><Settings2 size={15} /></IconButton>
                <IconButton label={status.revised ? 'Mark unrevised' : 'Mark revised'} onClick={() => onStatus(card.id, { revised: !status.revised, ...(status.revised ? {} : { revisionCount: status.revisionCount + 1, lastRevised: new Date().toISOString(), nextReviewAt: nextReviewDate(status.revisionCount) }) })}><Check size={15} /></IconButton>
                <IconButton label={status.difficult ? 'Remove difficult mark' : 'Mark difficult'} onClick={() => onStatus(card.id, { difficult: !status.difficult, revised: status.difficult ? status.revised : false, ...(status.difficult ? {} : { nextReviewAt: nextReviewDate(status.revisionCount, true) }) })}><Zap size={15} /></IconButton>
                <IconButton label="Edit card" onClick={() => onEdit(card)}><Pencil size={14} /></IconButton>
                <IconButton label="Delete card" onClick={() => onDelete(card)}><Trash2 size={14} /></IconButton>
              </div>{status.difficult && <span className="revision-table-status">Needs another look</span>}{status.revised && <span className="revision-table-status is-revised">Revised</span>}</td>
            </tr>;
          })}</tbody>
        </table>
        {tableLimit < cards.length && <button type="button" className="revision-table-load-more" onClick={() => setTableLimit((current) => Math.min(cards.length, current + 100))}>Load more cards <span>{Math.min(tableLimit, cards.length)} of {cards.length}</span></button>}
      </div> : <div className="feed-window" style={{ paddingTop: range[0] * height, paddingBottom: Math.max(0, cards.length - range[1]) * height }}>
        {cards.slice(range[0], range[1]).map((card, localIndex) => {
          const index = range[0] + localIndex;
          const status = statusFor(data, card.id);
          const originalCard = card.sourceCardId ? sourceCardsById.get(card.sourceCardId) : undefined;
          const isActive = index === position;
          const staged = isActive && motion === 'full';
          const visibleTitle = staged ? card.title?.slice(0, reveal.titleChars) : card.title;
          const visibleContent = staged ? activeChunks.slice(0, reveal.bodyChunks).join('') : card.content;
          const visibleHighlights = staged ? (card.highlights ?? []).slice(0, reveal.highlightCount) : card.highlights;
          const showExplanation = !staged || reveal.showExplanation;
          return <article key={card.id} className={`feed-slide ${isActive ? 'is-active' : ''}`} style={{ height }}>
            <div className={`knowledge-card card-tone-${(index % 4) + 1} ${card.type === 'formula' ? 'card-formula' : ''} ${card.type === 'example' ? 'card-example' : ''} ${presentation === 'math' ? 'math-view-card' : ''}`}>
              <div className="card-top"><span className="type-mark"><span className="type-dot" />{categoryLabel(categories, card.category)}</span><div className="card-actions-top"><IconButton label={status.bookmarked ? 'Remove bookmark' : 'Bookmark'} onClick={() => onStatus(card.id, { bookmarked: !status.bookmarked })}><Bookmark size={18} fill={status.bookmarked ? 'currentColor' : 'none'} /></IconButton><IconButton label="Open settings" onClick={onOpenSettings}><Settings2 size={17} /></IconButton><div className="menu-wrap"><IconButton label="Card options" onClick={() => setShowMenu(!showMenu)}><MoreHorizontal size={19} /></IconButton>{showMenu && <div className="card-menu"><button onClick={() => { onEdit(card); setShowMenu(false); }}>Edit card</button><button className="danger-text" onClick={() => { onDelete(card); setShowMenu(false); }}>Delete card</button></div>}</div></div></div>
              <div className="card-reading"><div className="card-copy">
                {visibleTitle && <h2 className={staged ? 'typewriter-title' : ''}>{presentation === 'math' && hasMathematicalNotation(card) ? renderMathText(visibleTitle) : visibleTitle}</h2>}
                {atomContext(card) && <p className="atom-context">{atomContext(card)}</p>}
                {card.question && (!staged || reveal.titleChars >= (card.title?.length ?? 0)) && <div className="question-line"><CircleHelp size={16} />{presentation === 'math' && hasMathematicalNotation(card) ? renderMathText(card.question) : card.question}</div>}
                <p className={`card-content ${card.type === 'table' || card.type === 'list' ? 'preserve-lines' : ''} ${presentation === 'math' ? hasMathematicalNotation(card) ? 'math-content-highlight' : 'math-content-plain' : ''} ${staged && card.type === 'formula' ? 'formula-reveal' : ''} ${staged && card.type === 'example' ? 'example-reveal' : ''}`}>{presentation === 'math' && hasMathematicalNotation(card) ? renderMathText(visibleContent) : visibleContent}{staged && !reveal.complete && <span className="typing-caret" aria-hidden="true" />}</p>
                {visibleHighlights?.length ? <ul className={`highlight-list ${staged ? 'staged-highlights' : ''}`}>{visibleHighlights.map((highlight, highlightIndex) => <li key={highlight} style={staged ? { animationDelay: `${highlightIndex * 105}ms` } : undefined}>{presentation === 'math' && hasMathematicalNotation(card) ? renderMathText(highlight) : highlight}</li>)}</ul> : null}
                {card.answer && <div className={`answer-box ${answerOpen ? 'is-open' : ''}`}><button onClick={() => setAnswerOpen(!answerOpen)}>{answerOpen ? 'Hide answer' : 'Reveal answer'}<ChevronDown size={15} /></button>{answerOpen && <p>{presentation === 'math' && hasMathematicalNotation(card) ? renderMathText(card.answer) : card.answer}</p>}</div>}
                {card.explanation && showExplanation && <div className="explanation explanation-reveal"><span>In context</span><p>{presentation === 'math' && hasMathematicalNotation(card) ? renderMathText(card.explanation) : card.explanation}</p></div>}
                <OriginalNoteDisclosure sourceCard={originalCard} />
              </div></div>
              <div className="card-bottom"><div className="tag-list">{(card.tags ?? []).slice(0, 3).map((tag) => <span key={tag}>#{tag}</span>)}</div><div className="card-bottom-meta">{card.source && <span>{card.source}</span>}{status.difficult && <span className="difficulty-badge">Needs another look</span>}</div><div className="slide-actions"><button className={`quick-action ${status.revised ? 'is-done' : ''}`} onClick={() => onStatus(card.id, { revised: !status.revised, ...(status.revised ? {} : { revisionCount: status.revisionCount + 1, lastRevised: new Date().toISOString(), nextReviewAt: nextReviewDate(status.revisionCount) }) })}><Check size={16} />{status.revised ? 'Revised' : 'Mark revised'}</button><button className={`quick-action ${status.difficult ? 'is-difficult' : ''}`} onClick={() => onStatus(card.id, { difficult: !status.difficult, revised: status.difficult ? status.revised : false, ...(status.difficult ? {} : { nextReviewAt: nextReviewDate(status.revisionCount, true) }) })}><Zap size={16} />{status.difficult ? 'Difficult' : 'Mark difficult'}</button></div></div>
              <div className="card-orbit" aria-hidden="true" />
            </div>
          </article>;
        })}
      </div>}
    </div>
    <div className="feed-controls"><button className="round-nav" aria-label="Previous card" onClick={() => goTo(position - 1)} disabled={position === 0}><ArrowUp size={18} /></button><span>{position === cards.length - 1 ? 'End of this mix' : 'Swipe or use ↑ ↓ to move'}</span><button className="round-nav next" aria-label="Next card" onClick={() => goTo(position + 1)} disabled={position === cards.length - 1}><ArrowDown size={18} /></button></div>
  </div>;
}

function nextReviewDate(count: number, sooner = false) {
  const days = sooner ? 1 : [1, 3, 7, 14, 30][Math.min(count, 4)];
  const date = new Date();
  date.setDate(date.getDate() + days);
  return date.toISOString();
}

function App() {
  const [data, setData] = useState<AppData>(() => makeAppData(defaultDocument));
  const [motion, setMotion] = useState<MotionMode>(initialMotionMode);
  const [animationPaused, setAnimationPaused] = useState(false);
  const [animationReplayKey, setAnimationReplayKey] = useState(0);
  const [animationSkipKey, setAnimationSkipKey] = useState(0);
  const [storageReady, setStorageReady] = useState(false);
  const [view, setView] = useState<View>('home');
  const [mode, setMode] = useState<FeedMode>('all');
  const [selectedCategories, setSelectedCategories] = useState<string[]>([]);
  const [categorySheet, setCategorySheet] = useState(false);
  const [mobileControlsOpen, setMobileControlsOpen] = useState(false);
  const [categorySearch, setCategorySearch] = useState('');
  const [search, setSearch] = useState('');
  const [searchOpen, setSearchOpen] = useState(false);
  const [modal, setModal] = useState<Modal>(null);
  const [toast, setToast] = useState('');
  const [sampleWelcome, setSampleWelcome] = useState(false);
  const [categoryFilter, setCategoryFilter] = useState('all');
  const [manageLimit, setManageLimit] = useState(100);
  const [importMode, setImportMode] = useState<'append' | 'replace'>('append');
  const [duplicateMode, setDuplicateMode] = useState<'skip' | 'update'>('skip');
  const importInput = useRef<HTMLInputElement>(null);

  function changeMotion(value: MotionMode) {
    setAnimationPaused(false);
    setMotion(value);
    try { localStorage.setItem(MOTION_STORAGE_KEY, value); } catch { /* Motion still changes for this session. */ }
  }

  useEffect(() => {
    let active = true;
    void loadLibrary(STORAGE_KEY).then((saved) => {
      if (!active) return;
      setData(mergeBundledLibrary(saved));
      if (!saved) setSampleWelcome(true);
      setStorageReady(true);
    }).catch(() => {
      if (!active) return;
      setSampleWelcome(true);
      setStorageReady(true);
      setToast('Could not read saved data. The bundled library is ready to use.');
    });
    return () => { active = false; };
  }, []);

  useEffect(() => {
    if (!storageReady || sampleWelcome) return;
    void saveLibrary(data, STORAGE_KEY).catch((error: unknown) => setToast(error instanceof Error ? error.message : 'Could not save this library.'));
  }, [data, sampleWelcome, storageReady]);

  useEffect(() => {
    if (!toast) return;
    const timer = window.setTimeout(() => setToast(''), 2600);
    return () => window.clearTimeout(timer);
  }, [toast]);

  useEffect(() => {
    document.documentElement.dataset.theme = data.theme;
  }, [data.theme]);

  useEffect(() => {
    const categoryIds = new Set(data.categories.map((category) => category.id));
    setSelectedCategories((current) => current.filter((id) => categoryIds.has(id)));
  }, [data.categories]);

  const categoryById = useMemo(() => new Map(data.categories.map((category) => [category.id, category.name])), [data.categories]);
  const categoriesById = useMemo(() => new Map(data.categories.map((category) => [category.id, category])), [data.categories]);
  const randomOrder = useMemo(() => {
    const cards = [...data.cards];
    for (let i = cards.length - 1; i > 0; i--) {
      const j = Math.floor(Math.random() * (i + 1));
      [cards[i], cards[j]] = [cards[j], cards[i]];
    }
    return cards;
  }, [data.cards]);
  const feedCards = useMemo(() => {
    let cards = (mode === 'random' ? randomOrder : data.cards).filter((card) => {
      if (view === 'bookmarks' && !statusFor(data, card.id).bookmarked) return false;
      if (selectedCategories.length && ['home', 'common'].includes(view) && !selectedCategories.some((id) => id === card.category || categoriesById.get(card.category)?.parentId === id)) return false;
      const query = search.trim().toLowerCase();
      if (query && !`${card.title ?? ''} ${card.content} ${card.explanation ?? ''} ${card.question ?? ''} ${card.answer ?? ''} ${(card.tags ?? []).join(' ')} ${categoryById.get(card.category) ?? ''}`.toLowerCase().includes(query)) return false;
      return true;
    });
    if (mode === 'unrevised') cards = cards.filter((card) => !statusFor(data, card.id).revised);
    if (mode === 'difficult') cards = cards.filter((card) => statusFor(data, card.id).difficult);
    if (mode === 'due') cards = cards.filter((card) => {
      const next = statusFor(data, card.id).nextReviewAt;
      return Boolean(next && new Date(next).getTime() <= Date.now());
    });
    if (mode === 'bookmarked' || view === 'bookmarks') cards = cards.filter((card) => statusFor(data, card.id).bookmarked);
    if (mode === 'recent') cards = [...cards].reverse();
    return cards;
  }, [data, view, selectedCategories, search, categoryById, categoriesById, mode, randomOrder]);

  const stats = useMemo(() => {
    const revised = data.cards.filter((card) => statusFor(data, card.id).revised).length;
    return {
      total: data.cards.length,
      categories: data.categories.length,
      revised,
      unrevised: data.cards.length - revised,
      difficult: data.cards.filter((card) => statusFor(data, card.id).difficult).length,
      bookmarked: data.cards.filter((card) => statusFor(data, card.id).bookmarked).length,
      progress: data.cards.length ? Math.round((revised / data.cards.length) * 100) : 0,
    };
  }, [data]);

  const title = navigation.find((item) => item.id === view)?.label ?? 'Home';
  const isFeed = ['home', 'common', 'bookmarks'].includes(view);
  const topLevelCategories = data.categories.filter((category) => !category.parentId);
  const pickerQuery = categorySearch.trim().toLowerCase();
  const pickerCategories = data.categories.filter((category) => {
    if (!pickerQuery) return true;
    const parentName = category.parentId ? categoriesById.get(category.parentId)?.name.toLowerCase() ?? '' : '';
    return category.name.toLowerCase().includes(pickerQuery) || parentName.includes(pickerQuery);
  });
  const manageCards = useMemo(() => data.cards.filter((card) =>
    (categoryFilter === 'all' || card.category === categoryFilter || categoriesById.get(card.category)?.parentId === categoryFilter) &&
    (!search || `${card.title ?? ''} ${card.content} ${card.question ?? ''} ${card.answer ?? ''} ${card.explanation ?? ''} ${categoryLabel(data.categories, card.category)} ${(card.tags ?? []).join(' ')}`.toLowerCase().includes(search.trim().toLowerCase())),
  ), [data.cards, data.categories, categoriesById, categoryFilter, search]);

  useEffect(() => { setManageLimit(100); }, [categoryFilter, search]);

  function updateStatus(id: string, update: Partial<RevisionStatus>) {
    setData((current) => ({ ...current, progress: { ...current.progress, [id]: { ...statusFor(current, id), ...update } } }));
  }

  function showFeed(nextMode: FeedMode, categories: string[] = []) {
    setMode(nextMode);
    setSelectedCategories(categories);
    setCategorySheet(false);
    setView(nextMode === 'bookmarked' ? 'bookmarks' : nextMode === 'all' && categories.length === 0 ? 'home' : 'common');
  }

  function navigate(next: View) {
    setView(next);
    setSearch('');
    if (next === 'home') { setMode('all'); setSelectedCategories([]); }
    else if (next === 'common') { setMode('all'); setSelectedCategories([]); }
    else if (next === 'bookmarks') setMode('bookmarked');
  }

  function showAllCards() {
    setView('home');
    setMode('all');
    setSelectedCategories([]);
    setSearch('');
    setMobileControlsOpen(false);
    setCategorySheet(false);
  }

  function saveCategory(name: string, category?: Category) {
    const value = name.trim();
    if (!value) return;
    setData((current) => category
      ? { ...current, categories: current.categories.map((item) => item.id === category.id ? { ...item, name: value } : item) }
      : { ...current, categories: [...current.categories, { id: uid('cat'), name: value }] });
    setModal(null);
    setToast(category ? 'Category renamed' : 'Category created');
  }

  function saveCard(card: RevisionCard) {
    setData((current) => {
      const exists = current.cards.some((item) => item.id === card.id);
      return { ...current, cards: exists ? current.cards.map((item) => item.id === card.id ? card : item) : [...current.cards, card] };
    });
    setModal(null);
    setToast('Card saved');
  }

  function deleteCard(card: RevisionCard) {
    if (!window.confirm(`Delete “${card.title || card.content.slice(0, 48)}”?`)) return;
    setData((current) => {
      const progress = { ...current.progress };
      delete progress[card.id];
      return makeAppData({ categories: current.categories, cards: current.cards.filter((item) => item.id !== card.id), sourceCards: current.sourceCards }, current.theme, progress);
    });
    setToast('Card deleted');
  }

  function duplicateCard(card: RevisionCard) {
    const copy = { ...card };
    delete copy.sourceCardId;
    delete copy.atomIndex;
    delete copy.atomCount;
    delete copy.atomField;
    saveCard({ ...copy, id: uid('card'), title: card.title ? `${card.title} copy` : undefined });
  }

  function completeCategoryDelete(category: Category, action: 'move' | 'delete', destination?: string) {
    setData((current) => {
      let cards = current.cards;
      let progress = current.progress;
      const linked = cards.filter((card) => card.category === category.id);
      if (action === 'move' && destination) cards = cards.map((card) => card.category === category.id ? { ...card, category: destination } : card);
      if (action === 'delete') {
        const removed = new Set(linked.map((card) => card.id));
        cards = cards.filter((card) => !removed.has(card.id));
        progress = Object.fromEntries(Object.entries(progress).filter(([id]) => !removed.has(id)));
      }
      const categories = current.categories.filter((item) => item.id !== category.id);
      const atomCategoryBySourceId = new Map<string, string>();
      for (const card of cards) if (card.sourceCardId && !atomCategoryBySourceId.has(card.sourceCardId)) atomCategoryBySourceId.set(card.sourceCardId, card.category);
      const sourceCards = (current.sourceCards ?? []).map((card) => {
        const activeCategory = atomCategoryBySourceId.get(card.id);
        return activeCategory ? { ...card, category: activeCategory } : card;
      });
      return makeAppData({ categories, cards, sourceCards }, current.theme, progress);
    });
    setModal(null);
    setToast('Category deleted');
  }

  function importFile(file?: File) {
    if (!file) return;
    void file.text().then((text) => {
      const document = validateImport(JSON.parse(text));
      setModal({ kind: 'import', document });
    }).catch((error: unknown) => setToast(error instanceof Error ? error.message : 'Could not read this JSON file.'));
    if (importInput.current) importInput.current.value = '';
  }

  function applyImport() {
    if (!modal || modal.kind !== 'import') return;
    const incoming = modal.document;
    if (importMode === 'replace') {
      setData((current) => makeAppData(incoming, current.theme, incoming.progress ?? {}));
      setToast('Library replaced from JSON');
    } else {
      const currentCategoryIds = new Map(data.categories.map((category) => [category.id, category]));
      const conflict = incoming.categories.find((category) => {
        const current = currentCategoryIds.get(category.id);
        return current && (current.name !== category.name || current.parentId !== category.parentId);
      });
      if (conflict) { setToast(`Category ID “${conflict.id}” already has a different name.`); return; }
      setData((current) => {
        const categories = [...current.categories];
        const knownCategories = new Set(categories.map((category) => category.id));
        incoming.categories.forEach((category) => { if (!knownCategories.has(category.id)) categories.push(category); });
        const cards = [...current.cards];
        const progress = { ...current.progress };
        const sourceCards = new Map((current.sourceCards ?? []).map((card) => [card.id, card]));
        const sourceCardMap = new Map<string, string>();
        for (const sourceCard of incoming.sourceCards ?? []) {
          let id = sourceCard.id;
          let suffix = 2;
          while (sourceCards.has(id) && JSON.stringify(sourceCards.get(id)) !== JSON.stringify({ ...sourceCard, id })) id = `${sourceCard.id}__import_${suffix++}`;
          sourceCardMap.set(sourceCard.id, id);
          if (!sourceCards.has(id)) sourceCards.set(id, { ...sourceCard, id });
        }
        const indexById = new Map(cards.map((card, index) => [card.id, index]));
        incoming.cards.forEach((incomingCard) => {
          const card = incomingCard.sourceCardId ? { ...incomingCard, sourceCardId: sourceCardMap.get(incomingCard.sourceCardId) ?? incomingCard.sourceCardId } : incomingCard;
          const existing = indexById.get(card.id);
          if (existing === undefined) { indexById.set(card.id, cards.length); cards.push(card); }
          else if (duplicateMode === 'update') cards[existing] = card;
          if (incoming.progress?.[card.id] && (existing === undefined || duplicateMode === 'update')) progress[card.id] = incoming.progress[card.id];
        });
        return makeAppData({ categories, cards, sourceCards: [...sourceCards.values()] }, current.theme, progress);
      });
      setToast('JSON added to your library');
    }
    setModal(null);
  }

  function resetLibrary() {
    if (!window.confirm('Reset the library to the bundled JSON files? Your browser edits will be removed.')) return;
    setData((current) => makeAppData(defaultDocument, current.theme));
    setSampleWelcome(false);
    setToast('Bundled library restored');
  }

  function startFresh(useSamples: boolean) {
    setData((current) => makeAppData(useSamples ? defaultDocument : { categories: [], cards: [] }, current.theme));
    setSampleWelcome(false);
  }

  useEffect(() => {
    function onKey(event: KeyboardEvent) {
      if (event.key === 'Escape') { setModal(null); setCategorySheet(false); setMobileControlsOpen(false); }
      if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 'k') { event.preventDefault(); setSearchOpen(true); window.setTimeout(() => document.querySelector<HTMLInputElement>('.global-search input')?.focus(), 0); }
    }
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, []);

  if (!storageReady) return <div className="boot-screen"><span className="brand-symbol"><Layers3 size={19} /></span><span>Opening your library…</span></div>;

  return <div className={`app-frame ${isFeed ? 'immersive-feed' : ''}`} data-theme={data.theme} data-motion={motion}>
    <aside className="sidebar">
      <button className="brand" onClick={() => showFeed('all')} aria-label="Go to home"><span className="brand-symbol"><Layers3 size={19} /></span><span className="brand-name">Reels<span>Revision</span></span></button>
      <div className="sidebar-section-label">Your space</div>
      <nav className="primary-nav">{navigation.map(({ id, label, icon: Icon }) => <button key={id} className={view === id ? 'active' : ''} onClick={() => navigate(id)}>{<Icon size={18} strokeWidth={1.8} />}<span>{label}</span>{id === 'bookmarks' && stats.bookmarked > 0 && <small>{stats.bookmarked}</small>}</button>)}</nav>
      <div className="sidebar-categories"><div className="sidebar-section-label">Collections <button aria-label="Add category" onClick={() => setModal({ kind: 'category' })}><Plus size={15} /></button></div>{topLevelCategories.slice(0, 5).map((category, index) => <button key={category.id} onClick={() => showFeed('all', [category.id])}><span className={`collection-dot dot-${index % 4}`} />{category.name}<small>{categoryCardCount(data.cards, data.categories, category)}</small></button>)}{topLevelCategories.length > 5 && <button className="all-collections" onClick={() => setView('categories')}>See all {topLevelCategories.length}</button>}</div>
      <div className="sidebar-foot"><div className="local-badge"><span />Stored on this device</div><button className="theme-toggle" onClick={() => setData((current) => ({ ...current, theme: current.theme === 'dark' ? 'light' : 'dark' }))}>{data.theme === 'dark' ? <Sun size={16} /> : <Moon size={16} />}{data.theme === 'dark' ? 'Light appearance' : 'Dark appearance'}</button><div className="sidebar-footnote">A little, remembered well.</div></div>
    </aside>

    <div className="app-main">
      <header className="topbar"><div className="topbar-title"><span className="mobile-brand-icon"><Layers3 size={17} /></span><div><div className="eyebrow">Your personal library</div><h1>{title}</h1></div></div><div className="topbar-actions">
        {searchOpen ? <div className="global-search"><Search size={16} /><input autoFocus value={search} onChange={(event) => setSearch(event.target.value)} placeholder="Search cards and categories" onKeyDown={(event) => event.key === 'Escape' && setSearchOpen(false)} /><button onClick={() => { setSearch(''); setSearchOpen(false); }} aria-label="Close search"><X size={16} /></button></div> : <IconButton label="Search" onClick={() => setSearchOpen(true)}><Search size={18} /></IconButton>}
        <button className="add-card-button" onClick={() => setModal({ kind: 'card' })}><Plus size={16} /><span>Add card</span></button>
      </div></header>

      <main className="view-content">
        {isFeed && <>
          <div className="feed-heading"><div><h2>{view === 'bookmarks' ? 'Worth keeping close' : view === 'common' ? 'A little from everywhere' : selectedCategories.length ? categoryById.get(selectedCategories[0]) ?? 'Your cards' : 'One thought at a time'}</h2><p>{view === 'bookmarks' ? 'The ideas you saved for another pass.' : `${feedCards.length} ${feedCards.length === 1 ? 'card' : 'cards'} in this mix`}</p></div><div className="feed-heading-actions">{view !== 'bookmarks' && <button className={`filter-button ${selectedCategories.length ? 'selected' : ''}`} onClick={() => setCategorySheet(true)}><Filter size={15} />{selectedCategories.length ? `${selectedCategories.length} selected` : 'Choose categories'}<ChevronDown size={14} /></button>}<div className="shuffle-count"><Shuffle size={15} /><span>{stats.progress}% revised</span></div></div></div>
          {view === 'common' && <div className="mode-pills" role="group" aria-label="Revision mix">{([{ id: 'all', label: 'All cards' }, { id: 'random', label: 'Shuffle' }, { id: 'unrevised', label: 'Unrevised' }, { id: 'difficult', label: 'Difficult' }, { id: 'bookmarked', label: 'Bookmarked' }, { id: 'recent', label: 'Recently added' }, { id: 'due', label: 'Due now' }] as const).map((item) => <button key={item.id} className={mode === item.id ? 'active' : ''} onClick={() => { setMode(item.id); setView(item.id === 'bookmarked' ? 'bookmarks' : 'common'); }}>{item.label}</button>)}</div>}
          <Feed cards={feedCards} categories={data.categories} data={data} motion={motion} paused={animationPaused} replayKey={animationReplayKey} skipKey={animationSkipKey} onStatus={updateStatus} onEdit={(card) => setModal({ kind: 'card', card })} onDelete={deleteCard} onClearFilters={showAllCards} onOpenSettings={() => setMobileControlsOpen(true)} />
        </>}

        {view === 'categories' && <section className="page-section"><div className="section-heading"><div><p>Make the structure your own</p><h2>Your categories</h2></div><button className="primary-button" onClick={() => setModal({ kind: 'category' })}><Plus size={16} />New category</button></div>
          {data.categories.length ? <div className="category-grid">{topLevelCategories.map((category, index) => { const children = data.categories.filter((child) => child.parentId === category.id); const ids = new Set([category.id, ...children.map((child) => child.id)]); const cards = data.cards.filter((card) => ids.has(card.category)); const done = cards.filter((card) => statusFor(data, card.id).revised).length; return <article className={`category-card ${children.length ? 'category-group' : ''}`} key={category.id}><div className="category-card-top"><span className={`collection-icon icon-${index % 4}`}><Layers3 size={18} /></span>{!children.length && <button className="quiet-icon" onClick={() => setModal({ kind: 'category', category })} aria-label={`Edit ${category.name}`}><Pencil size={15} /></button>}</div><h3>{category.name}</h3><p>{cards.length} {cards.length === 1 ? 'card' : 'cards'} · {done} revised{children.length ? ` · ${children.length} subcategories` : ''}</p><div className="category-progress"><span style={{ width: `${cards.length ? done / cards.length * 100 : 0}%` }} /></div><div className="category-card-actions"><button onClick={() => showFeed('all', [category.id])}>{children.length ? 'Open all cards' : 'Open feed'}<ArrowRight size={15} /></button>{!children.length && <button onClick={() => setModal({ kind: 'card', categoryId: category.id })}>Add card<Plus size={15} /></button>}</div>{children.length > 0 && <div className="subcategory-list">{children.map((child) => <div className="subcategory-row" key={child.id}><button className="subcategory-open" onClick={() => showFeed('all', [child.id])}>{child.name}<small>{categoryCardCount(data.cards, data.categories, child)}</small></button><IconButton label={`Add card to ${child.name}`} onClick={() => setModal({ kind: 'card', categoryId: child.id })}><Plus size={14} /></IconButton><IconButton label={`Edit ${child.name}`} onClick={() => setModal({ kind: 'category', category: child })}><Pencil size={14} /></IconButton></div>)}</div>}</article>; })}<button className="new-category-tile" onClick={() => setModal({ kind: 'category' })}><span><Plus size={20} /></span><strong>Create a category</strong><small>Group cards in a way that works for you.</small></button></div> : <div className="empty-panel"><div className="empty-mark"><LayoutGrid size={21} /></div><h3>No categories yet</h3><p>Create your first category, then start adding cards.</p><button className="primary-button" onClick={() => setModal({ kind: 'category' })}><Plus size={16} />Create category</button></div>}
        </section>}

        {view === 'manage' && <section className="page-section manage-page"><div className="section-heading"><div><p>Everything you have saved</p><h2>Library overview</h2></div><div className="manage-actions"><button className="secondary-button" onClick={() => saveFile(data, 'revision-library.json')}><FileDown size={16} />Export JSON</button><button className="secondary-button" onClick={() => importInput.current?.click()}><FileUp size={16} />Import JSON</button><input ref={importInput} type="file" accept=".json,application/json" hidden onChange={(event) => importFile(event.target.files?.[0])} /></div></div>
          <div className="stat-grid"><Stat label="Cards" value={stats.total} note="Across your library" icon={<Layers3 size={17} />} /><Stat label="Categories" value={stats.categories} note="Made for your way of thinking" icon={<LayoutGrid size={17} />} /><Stat label="Revised" value={stats.revised} note={`${stats.progress}% of all cards`} icon={<Check size={17} />} /><Stat label="Needs a look" value={stats.difficult} note={`${stats.unrevised} not revised yet`} icon={<Zap size={17} />} /></div>
          <div className="manage-toolbar"><div className="manage-title"><h3>All cards</h3><span>{manageCards.length} {manageCards.length === 1 ? 'card' : 'cards'}{manageCards.length > manageLimit ? ` · showing ${manageLimit}` : ''}</span></div><div className="toolbar-filters"><select value={categoryFilter} onChange={(event) => setCategoryFilter(event.target.value)} aria-label="Filter by category"><option value="all">Every category</option>{data.categories.map((category) => <option key={category.id} value={category.id}>{category.parentId ? `　↳ ${category.name}` : category.name}</option>)}</select><button className="secondary-button compact" onClick={resetLibrary}><Download size={15} />Reset library</button></div></div>
          {data.cards.length ? manageCards.length ? <><div className="card-table">{manageCards.slice(0, manageLimit).map((card) => { const status = statusFor(data, card.id); return <div className="card-row" key={card.id}><span className={`row-type-dot row-${card.type ?? 'fact'}`} /><div className="row-copy"><strong>{card.title || card.content.slice(0, 66)}</strong><span>{categoryLabel(data.categories, card.category)} · {card.type ?? 'fact'}</span></div><div className="row-status">{status.revised && <span className="state-pill done-pill">Revised</span>}{status.difficult && <span className="state-pill hard-pill">Difficult</span>}{status.bookmarked && <Bookmark size={14} />}</div><div className="row-actions"><IconButton label="Duplicate card" onClick={() => duplicateCard(card)}><Copy size={15} /></IconButton><IconButton label="Edit card" onClick={() => setModal({ kind: 'card', card })}><Pencil size={15} /></IconButton><IconButton label="Delete card" onClick={() => deleteCard(card)}><Trash2 size={15} /></IconButton></div></div>; })}</div>{manageCards.length > manageLimit && <button type="button" className="revision-table-load-more" onClick={() => setManageLimit((current) => current + 100)}>Load more cards <span>{manageLimit} of {manageCards.length}</span></button>}</> : <div className="empty-panel"><h3>No cards match those filters</h3><p>Try another category or search term.</p></div> : <div className="empty-panel"><h3>Your library is clear</h3><p>Add a card or import a JSON collection to get started.</p><button className="primary-button" onClick={() => setModal({ kind: 'card' })}><Plus size={16} />Create first card</button></div>}
          <div className="storage-note"><span className="local-badge"><span />Local only</span><p>Your library lives in this browser. Export a JSON backup to move it to another device.</p></div>
        </section>}
      </main>
      <nav className="mobile-nav">{navigation.map(({ id, label, icon: Icon }) => <button key={id} className={view === id ? 'active' : ''} onClick={() => navigate(id)}><Icon size={19} strokeWidth={1.8} /><span>{label}</span></button>)}</nav>
    </div>

    {isFeed && <div className="mobile-controls-wrap">
      {mobileControlsOpen && <>
        <button className="mobile-controls-scrim" aria-label="Close controls" onClick={() => setMobileControlsOpen(false)} />
        <section className="mobile-controls-panel" role="dialog" aria-modal="true" aria-labelledby="mobile-controls-title">
          <div className="mobile-controls-heading"><div className="mobile-controls-brand"><span className="brand-symbol"><Layers3 size={18} /></span><div><strong id="mobile-controls-title">Revision settings</strong><small>{stats.total} cards · {stats.progress}% revised</small></div></div><IconButton label="Close settings" onClick={() => setMobileControlsOpen(false)}><X size={18} /></IconButton></div>
          <div className="mobile-panel-section"><strong>Motion</strong><div className="mobile-mode-grid motion-grid">{([{ id: 'full', label: 'Full' }, { id: 'low', label: 'Low' }, { id: 'off', label: 'Off' }] as const).map((item) => <button key={item.id} aria-pressed={motion === item.id} className={motion === item.id ? 'active' : ''} onClick={() => changeMotion(item.id)}>{item.label}</button>)}</div></div>
          <div className="animation-controls"><strong>Card animation</strong><div><button onClick={() => { setAnimationPaused(false); setAnimationReplayKey((key) => key + 1); }} disabled={motion === 'off'}><RotateCcw size={14} />Replay</button><button onClick={() => setAnimationPaused((value) => !value)} disabled={motion !== 'full'}>{animationPaused ? <Play size={14} /> : <Pause size={14} />}{animationPaused ? 'Resume' : 'Pause'}</button><button onClick={() => { setAnimationPaused(false); setAnimationSkipKey((key) => key + 1); }} disabled={motion === 'off'}><SkipForward size={14} />Skip</button></div></div>
          <label className="mobile-panel-search"><Search size={16} /><input value={search} onChange={(event) => setSearch(event.target.value)} placeholder="Search cards" /></label>
          <div className="mobile-panel-section"><strong>Revision mode</strong><div className="mobile-mode-grid">{([{ id: 'all', label: 'All cards' }, { id: 'random', label: 'Shuffle' }, { id: 'unrevised', label: 'Unrevised' }, { id: 'difficult', label: 'Difficult' }, { id: 'bookmarked', label: 'Saved' }, { id: 'recent', label: 'Recent' }, { id: 'due', label: 'Due now' }] as const).map((item) => <button key={item.id} className={mode === item.id ? 'active' : ''} onClick={() => { setMode(item.id); setView(item.id === 'bookmarked' ? 'bookmarks' : 'common'); }}>{item.label}</button>)}</div></div>
          <div className="mobile-panel-section"><strong>Choose categories</strong><label className="mobile-panel-search compact"><Search size={15} /><input value={categorySearch} onChange={(event) => setCategorySearch(event.target.value)} placeholder="Search categories" /></label><div className="mobile-category-list">{pickerCategories.map((category) => <label className={category.parentId ? 'subcategory-option' : ''} key={category.id}><input type="checkbox" checked={selectedCategories.includes(category.id)} onChange={(event) => setSelectedCategories((current) => event.target.checked ? [...current, category.id] : current.filter((id) => id !== category.id))} /><span>{category.parentId ? `↳ ${category.name}` : category.name}</span><small>{categoryCardCount(data.cards, data.categories, category)}</small></label>)}{!pickerCategories.length && <p className="category-empty">No categories match.</p>}</div><button className="primary-button mobile-apply" onClick={() => { setView(selectedCategories.length ? 'common' : 'home'); setMode('all'); setMobileControlsOpen(false); }}>Show cards</button></div>
          <div className="mobile-panel-links">{navigation.map(({ id, label, icon: Icon }) => <button key={id} onClick={() => { navigate(id); setMobileControlsOpen(false); }}><Icon size={17} />{label}<ChevronRight size={15} /></button>)}<button onClick={() => setData((current) => ({ ...current, theme: current.theme === 'dark' ? 'light' : 'dark' }))}>{data.theme === 'dark' ? <Sun size={17} /> : <Moon size={17} />}{data.theme === 'dark' ? 'Light appearance' : 'Dark appearance'}<ChevronRight size={15} /></button></div>
        </section>
      </>}
    </div>}

    {categorySheet && <div className="sheet-backdrop" onMouseDown={(event) => event.target === event.currentTarget && setCategorySheet(false)}><section className="category-sheet" role="dialog" aria-modal="true" aria-labelledby="category-sheet-title"><div className="sheet-handle" /><div className="modal-heading"><div><p>Build a custom mix</p><h2 id="category-sheet-title">Choose categories</h2></div><IconButton label="Close" onClick={() => setCategorySheet(false)}><X size={18} /></IconButton></div>{data.categories.length ? <div className="category-check-list">{data.categories.map((category) => <label className={category.parentId ? 'subcategory-option' : ''} key={category.id}><input type="checkbox" checked={selectedCategories.includes(category.id)} onChange={(event) => setSelectedCategories((current) => event.target.checked ? [...current, category.id] : current.filter((id) => id !== category.id))} /><span>{category.parentId ? `↳ ${category.name}` : category.name}</span><small>{categoryCardCount(data.cards, data.categories, category)}</small></label>)}</div> : <p className="muted-copy">Create a category to make a custom mix.</p>}<div className="modal-footer"><button className="text-button" onClick={() => setSelectedCategories([])}>Clear selection</button><button className="primary-button" onClick={() => { setView('common'); setMode('all'); setCategorySheet(false); }}>Show mix <ArrowRight size={15} /></button></div></section></div>}

    {sampleWelcome && <div className="welcome-backdrop"><section className="welcome-dialog"><span className="welcome-glyph"><Layers3 size={23} /></span><p className="eyebrow">A space for what you want to keep</p><h2>Start with a few cards,<br />or make this your own.</h2><p className="welcome-copy">Reels Revision works with anything you want to remember. Your library stays on this device.</p><div className="welcome-options"><button className="primary-button" onClick={() => startFresh(true)}>Explore sample cards<ArrowRight size={16} /></button><button className="secondary-button" onClick={() => startFresh(false)}>Start with an empty library</button></div><span className="welcome-footnote">Edit, remove, or replace every sample.</span></section></div>}

    {modal?.kind === 'card' && <CardEditor card={modal.card} categoryId={modal.categoryId} categories={data.categories} onClose={() => setModal(null)} onSave={saveCard} onCreateCategory={() => setModal({ kind: 'category' })} />}
    {modal?.kind === 'category' && <CategoryEditor category={modal.category} onClose={() => setModal(null)} onSave={(name) => saveCategory(name, modal.category)} onDelete={() => setModal({ kind: 'delete-category', category: modal.category! })} />}
    {modal?.kind === 'delete-category' && <DeleteCategoryDialog category={modal.category} categories={data.categories.filter((item) => !data.categories.some((child) => child.parentId === item.id))} cardCount={categoryCardCount(data.cards, data.categories, modal.category)} onClose={() => setModal(null)} onDelete={completeCategoryDelete} />}
    {modal?.kind === 'import' && <div className="dialog-backdrop"><section className="dialog import-dialog" role="dialog" aria-modal="true"><div className="modal-heading"><div><p>Bring cards into your library</p><h2>Import JSON</h2></div><IconButton label="Close" onClick={() => setModal(null)}><X size={18} /></IconButton></div><div className="import-summary"><strong>{modal.document.cards.length} cards</strong><span>in {modal.document.categories.length} categories</span></div><label className="field-label">Import mode<select value={importMode} onChange={(event) => setImportMode(event.target.value as 'append' | 'replace')}><option value="append">Add to my library</option><option value="replace">Replace my library</option></select></label>{importMode === 'append' && <label className="field-label">When a card ID already exists<select value={duplicateMode} onChange={(event) => setDuplicateMode(event.target.value as 'skip' | 'update')}><option value="skip">Keep my existing card</option><option value="update">Update it from this file</option></select></label>}<p className="dialog-hint">The file must use the standard categories and cards JSON structure. Invalid files are not applied.</p><div className="modal-footer"><button className="secondary-button" onClick={() => setModal(null)}>Cancel</button><button className="primary-button" onClick={applyImport}>{importMode === 'replace' ? 'Replace library' : 'Add cards'}</button></div></section></div>}
    {toast && <div className="toast" role="status">{toast}</div>}
  </div>;
}

function Stat({ label, value, note, icon }: { label: string; value: number; note: string; icon: ReactNode }) {
  return <article className="stat-card"><span className="stat-icon">{icon}</span><span className="stat-label">{label}</span><strong>{value}</strong><small>{note}</small></article>;
}

function CardEditor({ card, categoryId, categories, onClose, onSave, onCreateCategory }: { card?: RevisionCard; categoryId?: string; categories: Category[]; onClose: () => void; onSave: (card: RevisionCard) => void; onCreateCategory: () => void }) {
  const cardCategories = categories.filter((category) => !categories.some((child) => child.parentId === category.id));
  const [form, setForm] = useState(() => ({
    title: card?.title ?? '', category: card?.category ?? categoryId ?? cardCategories[0]?.id ?? '', type: card?.type ?? 'fact' as CardType,
    content: card?.content ?? '', question: card?.question ?? '', answer: card?.answer ?? '', explanation: card?.explanation ?? '',
    highlights: card?.highlights?.join('\n') ?? '', tags: card?.tags?.join(', ') ?? '', source: card?.source ?? '', date: card?.date ?? '', difficulty: card?.difficulty ?? '' as Difficulty | '',
  }));
  function set<K extends keyof typeof form>(key: K, value: (typeof form)[K]) { setForm((current) => ({ ...current, [key]: value })); }
  function submit(event: FormEvent) {
    event.preventDefault();
    if (!form.category) return;
    const atomicText = (value: string) => card?.sourceCardId
      ? value.replace(/[\r\n]+/g, ' ').replace(/[ \t]+/g, ' ').trim()
      : value.trim();
    onSave({
      id: card?.id ?? uid('card'), category: form.category, content: atomicText(form.content),
      ...(card?.sourceCardId ? { sourceCardId: card.sourceCardId } : {}),
      ...(card?.atomIndex !== undefined ? { atomIndex: card.atomIndex } : {}),
      ...(card?.atomCount !== undefined ? { atomCount: card.atomCount } : {}),
      ...(card?.atomField ? { atomField: card.atomField } : {}),
      ...(form.title.trim() ? { title: form.title.trim() } : {}), ...(form.type ? { type: form.type } : {}),
      ...(form.question.trim() ? { question: atomicText(form.question) } : {}), ...(form.answer.trim() ? { answer: atomicText(form.answer) } : {}),
      ...(form.explanation.trim() ? { explanation: atomicText(form.explanation) } : {}),
      ...(form.highlights.trim() ? { highlights: card?.sourceCardId ? [atomicText(form.highlights)] : form.highlights.split('\n').map((item) => item.trim()).filter(Boolean) } : {}),
      ...(form.tags.trim() ? { tags: form.tags.split(',').map((item) => item.trim()).filter(Boolean) } : {}),
      ...(form.source.trim() ? { source: form.source.trim() } : {}), ...(form.date ? { date: form.date } : {}),
      ...(form.difficulty ? { difficulty: form.difficulty as Difficulty } : {}),
    });
  }
  return <div className="dialog-backdrop"><section className="dialog card-editor" role="dialog" aria-modal="true" aria-labelledby="card-editor-title"><div className="modal-heading"><div><p>Your notes, your format</p><h2 id="card-editor-title">{card ? 'Edit card' : 'New card'}</h2></div><IconButton label="Close" onClick={onClose}><X size={18} /></IconButton></div>{cardCategories.length ? <form onSubmit={submit}><div className="form-grid"><label className="field-label">Title <span>optional</span><input value={form.title} onChange={(event) => set('title', event.target.value)} placeholder="Give this card a name" /></label><label className="field-label">Category<select value={form.category} onChange={(event) => set('category', event.target.value)}>{cardCategories.map((category) => <option value={category.id} key={category.id}>{categoryLabel(categories, category.id)}</option>)}</select></label><label className="field-label">Card type<select value={form.type} onChange={(event) => set('type', event.target.value as CardType)}>{cardTypes.map((type) => <option value={type.value} key={type.value}>{type.label}</option>)}</select></label><label className="field-label">Difficulty<select value={form.difficulty} onChange={(event) => set('difficulty', event.target.value as Difficulty | '')}><option value="">Not set</option><option value="easy">Easy</option><option value="medium">Medium</option><option value="hard">Hard</option></select></label><label className="field-label field-wide">Content <span>required</span><textarea required rows={4} value={form.content} onChange={(event) => set('content', event.target.value)} placeholder="Write the idea in your own words" /></label><label className="field-label field-wide">Question <span>optional</span><textarea rows={2} value={form.question} onChange={(event) => set('question', event.target.value)} placeholder="A prompt to recall" /></label><label className="field-label field-wide">Answer <span>optional</span><textarea rows={2} value={form.answer} onChange={(event) => set('answer', event.target.value)} placeholder="Reveal after you think" /></label><label className="field-label field-wide">Explanation <span>optional</span><textarea rows={2} value={form.explanation} onChange={(event) => set('explanation', event.target.value)} placeholder="Add context or a worked explanation" /></label><label className="field-label">Highlights <span>one per line</span><textarea rows={2} value={form.highlights} onChange={(event) => set('highlights', event.target.value)} placeholder="A key point" /></label><label className="field-label">Tags <span>comma separated</span><input value={form.tags} onChange={(event) => set('tags', event.target.value)} placeholder="ideas, review" /></label><label className="field-label">Source <span>optional</span><input value={form.source} onChange={(event) => set('source', event.target.value)} placeholder="Where this came from" /></label><label className="field-label">Date <span>optional</span><input type="date" value={form.date} onChange={(event) => set('date', event.target.value)} /></label></div><div className="modal-footer"><button type="button" className="secondary-button" onClick={onClose}>Cancel</button><button className="primary-button" type="submit">Save card</button></div></form> : <div className="empty-inline"><p>Create a category before adding a card.</p><button className="primary-button" onClick={onCreateCategory}><Plus size={15} />Create category</button></div>}</section></div>;
}

function CategoryEditor({ category, onClose, onSave, onDelete }: { category?: Category; onClose: () => void; onSave: (name: string) => void; onDelete: () => void }) {
  const [name, setName] = useState(category?.name ?? '');
  return <div className="dialog-backdrop"><section className="dialog small-dialog" role="dialog" aria-modal="true"><div className="modal-heading"><div><p>Organize your knowledge</p><h2>{category ? 'Rename category' : 'Create category'}</h2></div><IconButton label="Close" onClick={onClose}><X size={18} /></IconButton></div><form onSubmit={(event) => { event.preventDefault(); onSave(name); }}><label className="field-label">Category name<input autoFocus required maxLength={80} value={name} onChange={(event) => setName(event.target.value)} placeholder="A name that makes sense to you" /></label><div className="modal-footer">{category && <button type="button" className="text-button danger-text" onClick={onDelete}><Trash2 size={15} />Delete</button>}<span className="spacer" /><button type="button" className="secondary-button" onClick={onClose}>Cancel</button><button type="submit" className="primary-button">{category ? 'Save name' : 'Create category'}</button></div></form></section></div>;
}

function DeleteCategoryDialog({ category, categories, cardCount, onClose, onDelete }: { category: Category; categories: Category[]; cardCount: number; onClose: () => void; onDelete: (category: Category, action: 'move' | 'delete', destination?: string) => void }) {
  const destinations = categories.filter((item) => item.id !== category.id);
  const [action, setAction] = useState<'move' | 'delete'>(destinations.length ? 'move' : 'delete');
  const [destination, setDestination] = useState(destinations[0]?.id ?? '');
  return <div className="dialog-backdrop"><section className="dialog small-dialog" role="dialog" aria-modal="true"><div className="modal-heading"><div><p>Remove this collection</p><h2>Delete “{category.name}”?</h2></div><IconButton label="Close" onClick={onClose}><X size={18} /></IconButton></div><p className="dialog-hint">{cardCount ? `This category has ${cardCount} ${cardCount === 1 ? 'card' : 'cards'}.` : 'This category is empty.'}</p>{cardCount > 0 && <div className="delete-options">{destinations.length > 0 && <label><input type="radio" checked={action === 'move'} onChange={() => setAction('move')} />Move cards to another category</label>}<label><input type="radio" checked={action === 'delete'} onChange={() => setAction('delete')} />Delete its cards too</label></div>}{action === 'move' && cardCount > 0 && <label className="field-label">Move cards to<select value={destination} onChange={(event) => setDestination(event.target.value)}>{destinations.map((item) => <option key={item.id} value={item.id}>{item.name}</option>)}</select></label>}<div className="modal-footer"><button className="secondary-button" onClick={onClose}>Cancel</button><button className="primary-button" onClick={() => onDelete(category, action, destination)}>{action === 'move' && cardCount > 0 ? 'Move and delete' : 'Delete category'}</button></div></section></div>;
}

export default App;
