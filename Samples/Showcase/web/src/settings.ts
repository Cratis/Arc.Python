// Copyright (c) Cratis. All rights reserved.
// Licensed under the MIT license. See LICENSE file in the project root for full license information.
import { ObservableQueryTransferMode } from '@cratis/arc';
import { QueryTransportMethod } from '@cratis/arc/queries';

/** How the web app talks to the backend, and as whom. Kept in localStorage; changing it reloads the page. */
export interface Settings {
    transport: QueryTransportMethod;
    connections: number;
    direct: boolean;
    transfer: ObservableQueryTransferMode;
    tenant: string;
    user: string;
}

/** A user the demo can sign in as. Demonstration only: nothing here is a credential. */
export interface DemoUser {
    readonly id: string;
    readonly name: string;
    readonly roles: readonly string[];
}

/** The same users the backend lists at /.cratis/users for Lens (see main.py). */
export const demoUsers: readonly DemoUser[] = [
    { id: 'demo-user', name: 'Demo User', roles: ['User'] },
    { id: 'secure-user', name: 'Secure User', roles: ['User', 'CrossCuttingAuthorization'] }
];

/** The tenants the backend lists at /.cratis/tenants; an empty id is the default tenant. */
export const tenants = [{ id: '', name: 'Default' }, { id: 'acme', name: 'ACME' }, { id: 'globex', name: 'Globex' }];

const key = 'arc-python-showcase';
const defaults: Settings = {
    transport: QueryTransportMethod.WebSocket,
    connections: 1,
    direct: false,
    transfer: ObservableQueryTransferMode.Full,
    tenant: '',
    user: ''
};

export function loadSettings(): Settings {
    try {
        return { ...defaults, ...JSON.parse(localStorage.getItem(key) ?? '{}') as Partial<Settings> };
    } catch {
        return defaults;
    }
}

/** Store the settings and reload, so every subscription opens again with them. */
export function saveSettings(settings: Settings): void {
    localStorage.setItem(key, JSON.stringify(settings));
    location.reload();
}

const principalName = 'x-ms-client-principal';
const tenantName = 'x-cratis-tenant-id';

/** The base64 client principal that Arc reads from the x-ms-client-principal header in Development. */
function clientPrincipal(user: DemoUser): string {
    return btoa(JSON.stringify({ identityProvider: 'demo', userId: user.id, userDetails: user.name, userRoles: user.roles, claims: [] }));
}

function setCookie(name: string, value: string | undefined): void {
    document.cookie = value
        ? `${name}=${value}; path=/; SameSite=Lax`
        : `${name}=; path=/; expires=Thu, 01 Jan 1970 00:00:00 GMT`;
}

/**
 * The headers of the signed-in user and the tenant. HTTP requests carry them as headers; a WebSocket handshake or an
 * EventSource can only carry cookies, so they are kept in cookies too, which the backend's CookieIdentity turns back
 * into headers.
 */
export function identityHeaders(settings: Settings): Record<string, string> {
    const user = demoUsers.find(candidate => candidate.id === settings.user);
    const principal = user ? clientPrincipal(user) : undefined;
    setCookie(principalName, principal);
    setCookie(tenantName, settings.tenant || undefined);
    const headers: Record<string, string> = {};
    if (principal) headers[principalName] = principal;
    if (settings.tenant) headers[tenantName] = settings.tenant;
    return headers;
}
