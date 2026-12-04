const TOKEN_STORAGE_KEY = 'realworld-auth-token';

function canUseStorage() {
  return typeof window !== 'undefined' && typeof window.localStorage !== 'undefined';
}

export function getToken() {
  if (!canUseStorage()) {
    return null;
  }
