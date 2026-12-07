interface TrieNode<T> {
  children: Map<string, TrieNode<T>>;
  items: T[];
}

export class PrefixTrie<T> {
  private root: TrieNode<T> = { children: new Map(), items: [] };

  constructor(private readonly getKey: (item: T) => string) {}

  insert(prefixKey: string, item: T): void {
    const normalized = prefixKey.toLowerCase();
    let node = this.root;
    for (const ch of normalized) {
      let next = node.children.get(ch);
      if (!next) {
        next = { children: new Map(), items: [] };
        node.children.set(ch, next);
      }
      node = next;
    }
    const id = this.getKey(item);
    if (!node.items.some((existing) => this.getKey(existing) === id)) {
      node.items.push(item);
    }
  }

  search(prefix: string, limit = 8): T[] {
    const normalized = prefix.toLowerCase();
    let node = this.root;
    for (const ch of normalized) {
      const next = node.children.get(ch);
      if (!next) return [];
      node = next;
    }

    const results: T[] = [];
    const seen = new Set<string>();
    const queue: TrieNode<T>[] = [node];

    while (queue.length > 0 && results.length < limit) {
      const current = queue.shift()!;
      for (const item of current.items) {
        const key = this.getKey(item);
        if (!seen.has(key)) {
          seen.add(key);
          results.push(item);
          if (results.length >= limit) break;
        }
      }
      if (results.length < limit) {
        for (const child of current.children.values()) {
          queue.push(child);
        }
      }
    }
    return results;
  }
}

export function fuzzyScore(query: string, target: string): number {
  const q = query.trim().toLowerCase();
  const t = target.toLowerCase();
  if (!q) return 1;
  if (t === q) return 1000;
  if (t.startsWith(q)) return 500 - (t.length - q.length);
  const subIdx = t.indexOf(q);
  if (subIdx >= 0) return 300 - subIdx;

  let qi = 0;
  let score = 0;
  let consecutive = 0;
  for (let ti = 0; ti < t.length && qi < q.length; ti += 1) {
    if (t[ti] === q[qi]) {
      qi += 1;
      consecutive += 1;
      score += 10 + consecutive * 5;
    } else {
      consecutive = 0;
    }
  }
  return qi === q.length ? score : -1;
}
