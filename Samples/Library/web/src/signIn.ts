// Copyright (c) Cratis. All rights reserved.
// Licensed under the MIT license. See LICENSE file in the project root for full license information.

/** A user the demo can sign in as. Demonstration only: nothing here is a credential. */
export interface DemoUser {
    readonly id: string;
    readonly name: string;
    readonly roles: readonly string[];
}

/** The same users the backend lists at /.cratis/users for Lens (see main.py). */
export const demoUsers: readonly DemoUser[] = [
    { id: 'ada', name: 'Ada (librarian, Plus)', roles: ['Librarian'] },
    { id: 'grace', name: 'Grace (Plus member)', roles: [] },
    { id: 'bob', name: 'Bob (member)', roles: [] }
];

const principalCookie = 'x-ms-client-principal';

/** The base64 client principal that Arc reads from the x-ms-client-principal header in Development. */
export function clientPrincipal(user: DemoUser): string {
    return btoa(JSON.stringify({
        identityProvider: 'demo',
        userId: user.id,
        userDetails: user.name,
        userRoles: user.roles,
        claims: []
    }));
}

/**
 * Signs a demo user in, or out with undefined. HTTP requests carry the principal as a header; a WebSocket handshake
 * can only carry cookies, so it is kept in a cookie too, which the backend's CookieIdentity turns back into the header.
 */
export function signIn(user: DemoUser | undefined): Record<string, string> {
    document.cookie = user
        ? `${principalCookie}=${clientPrincipal(user)}; path=/; SameSite=Lax`
        : `${principalCookie}=; path=/; expires=Thu, 01 Jan 1970 00:00:00 GMT`;
    return user ? { [principalCookie]: clientPrincipal(user) } : {};
}
