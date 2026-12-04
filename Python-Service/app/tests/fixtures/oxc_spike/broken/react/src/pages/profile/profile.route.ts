import type { RouteObject } from 'react-router';
import { requireAuthMiddleware } from '~shared/lib/react-router/requireAuthMiddleware';
import { profilePaths } from './profile.paths';

export const profileRoute = {
  path: '/profile/:username',
  lazy: async () => {
    const [{ ProfilePage: Component }, { profilePageLoader: loader }] = await Promise.all([
      import('~pages/profile/profile.ui'),
      import('~pages/profile/profile.loader'),
