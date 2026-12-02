// SPDX-FileCopyrightText: Copyright (c) 2026, Hopsworks AB
// SPDX-License-Identifier: Apache-2.0

export type AppLocation = { project: string; app: string };

const PROXY_PATH = /\/pythonapp\/([^/]+)\/([^/]+)\/?/;

/**
 * The Hopsworks project and app this page is served as, read from the app
 * proxy's path (`/hopsworks-api/pythonapp/<project>/<app>/`); null when the
 * page is not served through the proxy, as in local development.
 */
export const appLocation = (pathname: string = window.location.pathname): AppLocation | null => {
	const match = PROXY_PATH.exec(pathname);
	if (match == null) return null;
	try {
		return { project: decodeURIComponent(match[1]), app: decodeURIComponent(match[2]) };
	} catch {
		return { project: match[1], app: match[2] };
	}
};
