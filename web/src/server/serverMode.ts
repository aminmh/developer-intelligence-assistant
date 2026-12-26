/**
 * Server mode: DIA on a public server (.archcore/installation/public-server-mode.spec.md). APP_DEPLOYMENT_MODE=production
 * turns it on. The web server then refuses to start with an unsafe secret or address (clause 6, F1, F2). An unknown
 * mode counts as server mode, and also stops the start.
 */
import express, { type Request, type RequestHandler, type Response } from 'express';

type Environment = Record<string, string | undefined>;

const mode = (env: Environment) => (env.APP_DEPLOYMENT_MODE || 'developer').trim().toLowerCase();

export function serverMode(env: Environment = process.env): boolean {
  return mode(env) !== 'developer';
}

const KNOWN_DEFAULTS = ['password', 'admin', 'my_gemini_api_key'];
const KNOWN_PLACEHOLDERS = /^(change-me|replace-with|generate-)/i;
const SIGNING_KEY = 32;
const PASSWORD = 16;

function secretProblem(value: string | undefined, minimum: number): string | null {
  const text = (value ?? '').trim();
  if (!text) return 'is missing';
  if (KNOWN_DEFAULTS.includes(text.toLowerCase()) || KNOWN_PLACEHOLDERS.test(text)) return 'is a published default';
  return text.length < minimum ? `is shorter than ${minimum} characters` : null;
}

const isHttps = (value: string | undefined): boolean => {
  try { return new URL(value ?? '').protocol === 'https:'; } catch { return false; }
};

/** What makes these settings unsafe for a public address, by name and never with a value; empty when they are safe. */
export function unsafeSettings(env: Environment = process.env): string[] {
  if (!serverMode(env)) return [];
  if (mode(env) !== 'production') return ['APP_DEPLOYMENT_MODE must be developer or production'];
  const problems: string[] = [];
  const secret = (name: string, minimum: number) => {
    const problem = secretProblem(env[name], minimum);
    if (problem) problems.push(`${name} ${problem}`);
  };
  secret('SESSION_SECRET', SIGNING_KEY);
  secret('RAG_CALLBACK_SECRET', SIGNING_KEY);
  secret('OIDC_CLIENT_SECRET', PASSWORD);
  // The bundled Keycloak reads these from the same file; an install with its own sign-in provider leaves them out.
  for (const name of ['KEYCLOAK_ADMIN_PASSWORD', 'KEYCLOAK_BOOTSTRAP_PASSWORD']) if (env[name]) secret(name, PASSWORD);
  if (env.NODE_ENV === 'development') problems.push('NODE_ENV is development, which signs everybody in as an administrator');
  if (!isHttps(env.WEB_ORIGIN)) problems.push('WEB_ORIGIN is not an https address');
  if (!isHttps(env.OIDC_ISSUER)) problems.push('OIDC_ISSUER is not an https address');
  if (env.SESSION_COOKIE_SECURE === 'false') problems.push('SESSION_COOKIE_SECURE is false');
  return problems;
}

/**
 * Parses request bodies before anybody is signed in. Documents need up to 100 MB; on a public server, only callers DIA
 * knows may send that much, so strangers cannot fill the memory (clause 15). Webhooks stay well below the small limit.
 */
export function bodyParsers(knownCaller: (req: Request) => boolean, verify?: (req: any, res: Response, buf: Buffer) => void): RequestHandler[] {
  const parsers = (limit: string) => [express.json({ limit, verify: verify as any }), express.urlencoded({ limit, extended: true })];
  const [known, stranger] = [parsers('100mb'), parsers('5mb')];
  return known.map((parser, index) => (req, res, next) =>
    (serverMode() && !knownCaller(req) ? stranger[index] : parser)(req, res, next));
}

export function refuseUnsafeStart(env: Environment = process.env): void {
  const problems = unsafeSettings(env);
  if (problems.length) throw new Error(`DIA does not start in server mode. Correct these settings in web/.env: ${problems.join('; ')}.`);
}
