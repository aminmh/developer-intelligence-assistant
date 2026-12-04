import type { RouteObject } from 'react-router';
import { requireAuthMiddleware } from '~shared/lib/react-router/requireAuthMiddleware';
import { homePaths } from './home.paths';

export const homeRoute = {
  path: '/',
  lazy: async () => {
    const [{ HomePage: Component }, { homePageLoader: loader }] = await Promise.all([
      import('~pages/home/home.ui'),
      import('~pages/home/home.loader'),
