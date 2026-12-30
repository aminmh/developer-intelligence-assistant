/**
 * The browser extension as a download, for Settings > Browser extension.
 *
 * The files come from the checkout this install runs from (`extension/live-screens`), so the download always has the
 * version that fits the app. The folder lies outside the web image; Compose mounts it and BROWSER_EXTENSION_DIR names it.
 */
import type { Express, Request, Response } from 'express';
import { readdir, readFile } from 'node:fs/promises';
import path from 'node:path';
import { crc32, deflateRawSync } from 'node:zlib';
import { needs } from './modules';

/**
 * The files are at the top of the ZIP: Finder and Windows then unpack them into one folder with this name, and the
 * folder the user picks is the one with manifest.json. Without a version, so that an update can take the same place.
 */
const ZIP_NAME = 'developer-assistant-extension.zip';
/** Tells the extension which Developer Assistant it came from, so nobody has to type the address. */
const CONNECTION = 'connection.json';
const SHIPPED = /\.(?:js|json|html|css|png)$/;
const UNAVAILABLE = 'The extension files are not part of this install.';

export interface BrowserExtensionDependencies {
  directory: string;
  /** The app's own address, from its configuration: a request could name another one. */
  webOrigin: string;
  getUser: (res: Response) => { sub?: string } | undefined;
}

/** What the browser loads: no tests, no development tools, no links out of the folder. */
async function shippedFiles(directory: string, below = ''): Promise<{ name: string; data: Buffer }[]> {
  const files: { name: string; data: Buffer }[] = [];
  const entries = await readdir(path.join(directory, below), { withFileTypes: true });
  for (const entry of entries.sort((a, b) => (a.name < b.name ? -1 : 1))) {
    const name = below ? `${below}/${entry.name}` : entry.name;
    if (entry.name.startsWith('.')) continue;
    if (entry.isDirectory()) { if (name !== 'dev') files.push(...await shippedFiles(directory, name)); }
    else if (entry.isFile() && SHIPPED.test(entry.name) && !entry.name.endsWith('.test.js')) files.push({ name, data: await readFile(path.join(directory, name)) });
  }
  return files;
}

/** A plain ZIP: UTF-8 names, deflated entries, one fixed date so that equal files give equal bytes. */
export function zip(files: { name: string; data: Buffer }[]): Buffer {
  const bodies: Buffer[] = [];
  const directory: Buffer[] = [];
  let offset = 0;
  for (const file of files) {
    const name = Buffer.from(file.name, 'utf8');
    const packed = deflateRawSync(file.data);
    const shared = Buffer.alloc(26);                     // the fields both headers have, from "version needed" on
    shared.writeUInt16LE(20, 0);
    shared.writeUInt16LE(0x0800, 2);                     // names are UTF-8
    shared.writeUInt16LE(8, 4);                          // deflate
    shared.writeUInt16LE(0x0021, 8);                     // 1980-01-01
    shared.writeUInt32LE(crc32(file.data), 10);
    shared.writeUInt32LE(packed.length, 14);
    shared.writeUInt32LE(file.data.length, 18);
    shared.writeUInt16LE(name.length, 22);
    bodies.push(Buffer.from('PK\x03\x04', 'latin1'), shared, name, packed);
    const rest = Buffer.alloc(14);                       // no comment, disk 0, no attributes
    rest.writeUInt32LE(offset, 10);
    directory.push(Buffer.from('PK\x01\x02\x14\x00', 'latin1'), shared, rest, name);
    offset += 4 + shared.length + name.length + packed.length;
  }
  const listing = Buffer.concat(directory);
  const end = Buffer.alloc(22);
  end.write('PK\x05\x06', 0, 'latin1');
  end.writeUInt16LE(files.length, 8);
  end.writeUInt16LE(files.length, 10);
  end.writeUInt32LE(listing.length, 12);
  end.writeUInt32LE(offset, 16);
  return Buffer.concat([...bodies, listing, end]);
}

export function registerBrowserExtensionRoutes(app: Express, deps: BrowserExtensionDependencies): void {
  const version = async (): Promise<string | null> => {
    try {
      const found = JSON.parse(await readFile(path.join(deps.directory, 'manifest.json'), 'utf8')).version;
      return typeof found === 'string' && /^\d+(?:\.\d+){0,3}$/.test(found) ? found : null;
    } catch { return null; }
  };
  const signedIn = (res: Response) => {
    if (deps.getUser(res)?.sub) return true;
    res.status(401).json({ detail: 'Sign in first.' });
    return false;
  };

  app.get('/api/browser-extension', needs('frontend'), async (_req: Request, res: Response) => {
    if (!signedIn(res)) return;
    res.set('Cache-Control', 'no-store').json({ version: await version() });
  });

  app.get('/api/browser-extension/download', needs('frontend'), async (_req: Request, res: Response) => {
    if (!signedIn(res)) return;
    if (!await version()) return res.status(404).json({ detail: UNAVAILABLE });
    try {
      return res.set({ 'Content-Type': 'application/zip', 'Cache-Control': 'no-store',
        'Content-Disposition': `attachment; filename="${ZIP_NAME}"` }).send(zip([...(await shippedFiles(deps.directory)).filter((file) => file.name !== CONNECTION),
        { name: CONNECTION, data: Buffer.from(`${JSON.stringify({ address: deps.webOrigin.replace(/\/+$/, '') })}\n`) }]));
    } catch { return res.status(500).json({ detail: 'The extension could not be packed. Try again.' }); }
  });
}
