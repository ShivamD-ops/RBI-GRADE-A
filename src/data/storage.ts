import type { AppData } from '../types';
import { readSavedData } from './loadData';

const DATABASE = 'reels-revision';
const STORE = 'library';

function bytesToBase64(bytes: Uint8Array) {
  let binary = '';
  const chunkSize = 0x8000;
  for (let offset = 0; offset < bytes.length; offset += chunkSize) {
    binary += String.fromCharCode(...bytes.subarray(offset, offset + chunkSize));
  }
  return btoa(binary);
}

async function serializeFallback(data: AppData) {
  const serialized = JSON.stringify(data);
  if (typeof CompressionStream === 'undefined') return serialized;
  const stream = new Blob([serialized]).stream().pipeThrough(new CompressionStream('gzip'));
  const bytes = new Uint8Array(await new Response(stream).arrayBuffer());
  return `gzip:${bytesToBase64(bytes)}`;
}

function openDatabase(): Promise<IDBDatabase> {
  return new Promise((resolve, reject) => {
    const request = indexedDB.open(DATABASE, 1);
    request.onupgradeneeded = () => request.result.createObjectStore(STORE);
    request.onsuccess = () => resolve(request.result);
    request.onerror = () => reject(request.error ?? new Error('Could not open browser storage.'));
  });
}

function readDatabase(db: IDBDatabase): Promise<AppData | null> {
  return new Promise((resolve, reject) => {
    const request = db.transaction(STORE, 'readonly').objectStore(STORE).get('current');
    request.onsuccess = () => resolve(request.result ?? null);
    request.onerror = () => reject(request.error ?? new Error('Could not read browser storage.'));
  });
}

function writeDatabase(db: IDBDatabase, data: AppData): Promise<void> {
  return new Promise((resolve, reject) => {
    const transaction = db.transaction(STORE, 'readwrite');
    transaction.objectStore(STORE).put(data, 'current');
    transaction.oncomplete = () => resolve();
    transaction.onerror = () => reject(transaction.error ?? new Error('Could not write browser storage.'));
    transaction.onabort = () => reject(transaction.error ?? new Error('Browser storage write was cancelled.'));
  });
}

export async function loadLibrary(fallbackKey: string): Promise<AppData | null> {
  try {
    if (!('indexedDB' in window)) throw new Error('IndexedDB is unavailable.');
    const db = await openDatabase();
    const saved = await readDatabase(db);
    db.close();
    if (saved) return saved;
  } catch {
    // Fall back to localStorage if IndexedDB is blocked by the browser.
  }
  return readSavedData(fallbackKey);
}

export async function saveLibrary(data: AppData, fallbackKey: string): Promise<void> {
  try {
    if (!('indexedDB' in window)) throw new Error('IndexedDB is unavailable.');
    const db = await openDatabase();
    await writeDatabase(db, data);
    db.close();
  } catch {
    try { localStorage.setItem(fallbackKey, await serializeFallback(data)); }
    catch { throw new Error('Could not save this library. Export a JSON backup and remove older cards.'); }
  }
}
