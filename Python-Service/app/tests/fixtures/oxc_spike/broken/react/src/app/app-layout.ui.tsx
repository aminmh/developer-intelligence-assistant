import { IoCreateOutline, IoSettingsSharp } from 'react-icons/io5';
import { useLoaderData, Outlet, NavLink } from 'react-router';
import { UserResponse } from '~shared/api/generated/schemas/userResponse.zod';
import { GlobalProgressBar } from '~shared/ui/global-progress-bar/global-progress-bar.ui';
import { AppLoaderData } from './app.loader';

export function Layout() {
  const { userData } = useLoaderData<AppLoaderData>();
  const { user } = userData || {};

  return (
    <>
      <GlobalProgressBar />
      <nav className="navbar navbar-light">
        <div className="container">
          <NavLink className="navbar-brand" to="/">
            conduit
          </NavLink>
          <ul className="nav navbar-nav pull-xs-right">
            <li className="nav-item">
              <NavLink className="nav-link" to="/">
                Home
              </NavLink>
            </li>
            {user ? <UserLinks user={user} /> : <GuestLinks />}
          </ul>
