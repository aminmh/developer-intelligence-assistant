// What a developer gives a live part to authenticate with: a Bearer token, or a login to try. Kept in memory only.
export type LiveAuthDraft = {
  method: 'bearer' | 'login'; token: string; login_path: string; body: 'json' | 'form';
  username_field: string; password_field: string; token_field: string; username: string; password: string;
};

export type LoginDefaults = { login_path?: string | null; username_field?: string | null; password_field?: string | null };

export const newAuthDraft = (method: LiveAuthDraft['method'], login: LoginDefaults = {}): LiveAuthDraft => ({
  method, token: '', login_path: login.login_path || '/login', body: 'json',
  username_field: login.username_field || 'email', password_field: login.password_field || 'password',
  token_field: 'token', username: '', password: '',
});

// The request body for the chosen method, without the other method's secrets.
export const authPayload = (draft: LiveAuthDraft): Record<string, string> => {
  if (draft.method === 'bearer') return { method: 'bearer', token: draft.token };
  const { token: _token, ...login } = draft;
  return login;
};

// Whether the developer filled in enough to try it; an untouched form is not sent.
export const authFilled = (draft: LiveAuthDraft) => (draft.method === 'bearer'
  ? !!draft.token.trim() : !!(draft.login_path && draft.username && draft.password));
