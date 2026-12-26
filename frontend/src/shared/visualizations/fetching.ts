/** What could not be fetched: the network's fault or the server's, never the preset's. */
export class Unavailable extends Error {}

/** How long a preset's own files may take: a connection that hangs must not hold up the next preset. */
export const FILE_LIMIT_MS = 20_000;

async function ask<T>(url: string, limit: number | undefined, read: (response: Response) => Promise<T>): Promise<T> {
  try {
    const response = await fetch(url, { credentials: "same-origin", ...(limit ? { signal: AbortSignal.timeout(limit) } : {}) });
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    return await read(response);
  } catch (error) {
    throw new Unavailable(`${url}: ${error instanceof Error ? error.message : String(error)}`);
  }
}

/** A file of this site, given up on after `limit` ms when there is one. */
export const fetchJson = (url: string, limit?: number): Promise<unknown> => ask(url, limit, (response) => response.json() as Promise<unknown>);
export const fetchBlob = (url: string, limit?: number): Promise<Blob> => ask(url, limit, (response) => response.blob());
